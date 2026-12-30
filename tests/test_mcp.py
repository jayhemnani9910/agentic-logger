import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from time import tzset

import pytest

ROOT = os.path.join(os.path.dirname(__file__), '..')
sys.path.insert(0, ROOT)

import mcp_server  # noqa: E402


@pytest.fixture
def history(app, client, monkeypatch, tmp_path):
    """The MCP tools talking to the test API, with one event of each kind from a minute ago"""
    from extensions import db
    from models_extended import ActivityEvent, ClipboardEvent, CommandEvent

    def call_api(path, body=None, **params):
        response = client.post(path, json=body) if body else client.get(path, query_string=params)
        assert response.status_code == 200
        return response.get_json()

    monkeypatch.setattr(mcp_server, 'call_api', call_api)
    monkeypatch.setattr(mcp_server, 'LOG_FILE', str(tmp_path / 'log' / 'mcp.log'))
    monkeypatch.delenv('MCP_SHARE', raising=False)
    when = datetime.utcnow() - timedelta(minutes=1)
    rows = [CommandEvent(command='mcpword deploy', working_directory='/repo', exit_code=1, timestamp=when),
            CommandEvent(command='mcpword --password hunter2', timestamp=when),  # saved before the filter knew it
            CommandEvent(command='mcpword long ago', timestamp=when - timedelta(days=45)),
            ClipboardEvent(raw_content='mcpword \x1b[31mred\x1b[0m hid\u200bden' + 'x' * 900, timestamp=when),
            ActivityEvent(window_title='mcpword window', application='Firefox', timestamp=when)]
    with app.app_context():
        db.session.add_all(rows)
        db.session.commit()
        yield when
        for row in rows:
            db.session.delete(row)
        db.session.commit()


def test_mcp_shares_only_commands_by_default(history, tmp_path):
    reply = mcp_server.search_history('mcpword', days=999)

    assert sorted(event['text'] for event in reply['events']) == ['[SENSITIVE_CONTENT_FILTERED]', 'mcpword deploy']
    assert {'folder': '/repo', 'exit_code': 1}.items() <= next(e for e in reply['events'] if 'deploy' in e['text']).items()
    log = tmp_path / 'log' / 'mcp.log'
    assert json.loads(log.read_text())['events'] == 2
    assert log.stat().st_mode & 0o777 == 0o600


def test_mcp_shares_more_when_asked_and_cleans_it(history, monkeypatch):
    monkeypatch.setenv('MCP_SHARE', 'clipboard, windows')
    reply = mcp_server.history_around(history.isoformat() + 'Z')

    ours = {event['kind']: event for event in reply['events'] if 'mcpword' in event['text']}
    assert set(ours) == {'clipboard', 'windows'} and not [e for e in reply['events'] if e['kind'] == 'commands']
    assert ours['clipboard']['text'].startswith('mcpword red hidden') and len(ours['clipboard']['text']) == 501


def test_mcp_shares_nothing_for_unknown_kinds(history, monkeypatch):
    monkeypatch.setenv('MCP_SHARE', 'everything')
    assert mcp_server.search_history('mcpword')['events'] == []
    assert mcp_server.history_around(history.isoformat())['events'] == []


def test_mcp_refuses_old_or_odd_times():
    for time in ('last week', (datetime.now(timezone.utc) - timedelta(days=60)).isoformat()):
        with pytest.raises(RuntimeError):
            mcp_server.history_around(time)


def test_mcp_replies_stay_small(monkeypatch):
    item = {'type': 'command', 'timestamp': 'now', 'text': 'x y' * 1000, 'folder': None, 'exit_code': 0}
    assert len(json.dumps(mcp_server.as_reply([item] * 100, 20))) < mcp_server.MAX_REPLY + 200


def test_mcp_speaks_the_protocol(tmp_path):
    python = os.path.join(ROOT, '.venv-mcp/bin/python')
    if not os.path.exists(python):
        pytest.skip('run ./mcp.sh --install first')
    messages = [
        {'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18', 'capabilities': {},
                                                     'clientInfo': {'name': 'test', 'version': '1'}}},
        {'method': 'notifications/initialized'},
        {'id': 2, 'method': 'tools/list'},
        {'id': 3, 'method': 'tools/call', 'params': {'name': 'search_history', 'arguments': {'query': 'a'}}},
    ]
    env = {'HOME': str(tmp_path), 'PATH': os.environ['PATH'], 'AGENTIC_LOGGER_API': 'http://127.0.0.1:1'}
    server = subprocess.Popen([python, os.path.join(ROOT, 'mcp_server.py')], env=env, text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    assert server.stdin and server.stdout
    answers = {}
    try:
        for message in messages:
            server.stdin.write(json.dumps({'jsonrpc': '2.0', **message}) + '\n')
            server.stdin.flush()
            if 'id' in message:
                answers[message['id']] = json.loads(server.stdout.readline())['result']
    finally:
        server.kill()

    tools = answers[2]['tools']
    assert [tool['name'] for tool in tools] == ['search_history', 'history_around']
    assert all(tool['annotations']['readOnlyHint'] for tool in tools)
    assert answers[3]['isError'] and 'not running' in answers[3]['content'][0]['text']


def test_mcp_searches_by_meaning_within_the_time_asked(history, app, monkeypatch):
    import search
    from extensions import db
    from models_extended import CommandEvent

    monkeypatch.setattr(search.embedder, 'generate_embedding', lambda text: [1.0, 0.0])
    with app.app_context():
        CommandEvent.query.filter(CommandEvent.command.like('mcpword%')).update({'embedding': [1.0, 0.1]})
        db.session.commit()

    texts = [event['text'] for event in mcp_server.search_history('ship it', by_meaning=True)['events']]
    assert 'mcpword deploy' in texts and 'mcpword long ago' not in texts
    monkeypatch.setenv('MCP_SHARE', 'nothing')
    assert mcp_server.search_history('ship it', by_meaning=True)['events'] == []


def test_mcp_by_meaning_filters_a_credential_across_the_cut(history, app, monkeypatch):
    import search
    from extensions import db
    from models_extended import ClipboardEvent

    monkeypatch.setattr(search.embedder, 'generate_embedding', lambda text: [1.0, 0.0])
    monkeypatch.setenv('MCP_SHARE', 'clipboard')
    # Saved before the filter knew it, with the password around character 500
    copy = ClipboardEvent(raw_content='mcpcut ' + 'x ' * 230 + 'postgres://admin:Madeup-Pa55phrase-12345@db.example/x',
                          timestamp=datetime.utcnow(), embedding=[1.0, 0.0])
    with app.app_context():
        db.session.add(copy)
        db.session.commit()
        try:
            events = mcp_server.search_history('ship it', by_meaning=True)['events']
            assert any(event['kind'] == 'clipboard' for event in events) and 'Madeup' not in str(events)
        finally:
            db.session.delete(copy)
            db.session.commit()


def test_mcp_history_around_fills_the_places_asked_for(app, client, monkeypatch):
    from datetime import datetime, timedelta
    from extensions import db
    from models_extended import CommandEvent

    monkeypatch.setattr(mcp_server, 'call_api', lambda path, **params: client.get(path, query_string=params).get_json())
    monkeypatch.setattr(mcp_server, 'log_call', lambda *a: None)
    now = datetime.utcnow() - timedelta(days=3)  # No other test saves anything there
    with app.app_context():
        saved = [CommandEvent(command=f'around {i}', timestamp=now - timedelta(seconds=60 - i)) for i in range(20)]
        db.session.add_all(saved)
        db.session.commit()
        ids = [event.id for event in saved]
    asked = {(limit, back): [event['text'] for event in mcp_server.history_around(
        (now - timedelta(seconds=back)).isoformat() + 'Z', minutes=1, limit=limit)['events']]
        for limit, back in ((20, 0), (5, 0), (1, 0), (6, 50))}
    with app.app_context():
        CommandEvent.query.filter(CommandEvent.id.in_(ids)).delete()
        db.session.commit()
    assert asked[20, 0] == [f'around {i}' for i in range(20)]
    assert asked[5, 0] == [f'around {i}' for i in range(15, 20)]
    assert asked[1, 0] == ['around 19']
    assert asked[6, 50] == [f'around {i}' for i in range(7, 13)]


def test_mcp_takes_a_time_without_a_zone_as_local(monkeypatch):
    asked = []
    monkeypatch.setattr(mcp_server, 'call_api', lambda path, **params: asked.append(params['at']) or {'data': []})
    monkeypatch.setattr(mcp_server, 'log_call', lambda *a: None)
    monkeypatch.setenv('TZ', 'Asia/Kolkata')
    tzset()
    try:
        mcp_server.history_around(datetime.now().replace(microsecond=0, tzinfo=None).isoformat())
    finally:
        monkeypatch.undo()
        tzset()
    assert abs(datetime.now(timezone.utc) - datetime.fromisoformat(asked[0])) < timedelta(seconds=30)


def test_mcp_history_around_keeps_what_is_nearest_when_it_does_not_fit(app, monkeypatch):
    when = datetime.utcnow()
    items = [{'type': 'command', 'timestamp': (when + timedelta(seconds=i)).isoformat() + 'Z', 'folder': None,
              'text': f'n{i:02} ' + 'नमस्ते ' * 70, 'exit_code': 0} for i in range(-19, 1)]
    monkeypatch.setattr(mcp_server, 'call_api', lambda *args, **kwargs: {'data': items})
    monkeypatch.setattr(mcp_server, 'log_call', lambda *args: None)

    kept = [event['text'][:3] for event in mcp_server.history_around(when.isoformat() + 'Z')['events']]
    assert 10 < len(kept) < 20 and kept == [item['text'][:3] for item in items][-len(kept):]


def test_mcp_says_when_a_reply_leaves_events_out(monkeypatch):
    monkeypatch.setenv('MCP_SHARE', 'commands')
    item = {'type': 'command', 'timestamp': '2026-01-01T00:00:00Z', 'text': 'echo ' + 'ह' * 490, 'folder': None,
            'exit_code': 0}
    full, rest = mcp_server.as_reply([item] * 20, 20), mcp_server.as_reply([item] * 3, 20)
    assert 'left_out' in full and len(full['events']) < 20 and 'left_out' not in rest
    assert len(json.dumps(full, ensure_ascii=False)) < mcp_server.MAX_REPLY + 300


@pytest.mark.parametrize('answer, reason', [
    (TimeoutError(), 'took too long'), (ConnectionRefusedError(), 'not running'), (b'<html>', 'is not the history API')])
def test_mcp_gives_the_reason_when_the_api_fails(monkeypatch, answer, reason):
    import io

    def urlopen(request, timeout):
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(answer)

    monkeypatch.setattr(mcp_server, 'urlopen', urlopen)
    with pytest.raises(RuntimeError, match=reason):
        mcp_server.search_history('word')


def test_mcp_refuses_a_time_before_all_time_zones():
    with pytest.raises(RuntimeError, match='must look like|Only the last'):
        mcp_server.history_around('0001-01-01')


@pytest.mark.parametrize('there, left_out', [(5, False), (6, True)])
def test_mcp_says_when_the_limit_leaves_events_out(monkeypatch, there, left_out):
    at = datetime.now(timezone.utc)
    items = [{'type': 'command', 'timestamp': (at + timedelta(seconds=n - 3)).isoformat(), 'text': f'true {n}', 'folder': None,
              'exit_code': 0} for n in range(there)]
    monkeypatch.setattr(mcp_server, 'log_call', lambda *args: None)
    monkeypatch.setattr(mcp_server, 'call_api', lambda path, body=None, **params: {'data': items[:(body or params)['limit']]})
    for reply in (mcp_server.search_history('true', limit=5), mcp_server.history_around(at.isoformat(), limit=5)):
        assert len(reply['events']) == 5 and ('left_out' in reply) == left_out


def test_mcp_hides_a_misread_key_from_an_older_picture(monkeypatch):
    monkeypatch.setenv('MCP_SHARE', 'clipboard')
    item = {'type': 'clipboard', 'timestamp': '2026-01-01T00:00:00Z', 'title': 'image: Firefox', 'app': 'Firefox',
            'text': 'Your new key\nghp_aB3dE5f67hI9KL ImN2pQ4rS6tUBVWOxY22A4'}
    event, = mcp_server.as_reply([item], 5)['events']
    assert event['text'] == '[SENSITIVE_CONTENT_FILTERED]'


def test_mcp_hides_the_lines_of_a_key_saved_before_the_filter_knew_them():
    line = 'b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAAAAABAAAAMwAAAAtzc2gt'
    item = {'type': 'command', 'timestamp': 'x', 'text': line, 'folder': '/repo', 'exit_code': 0}
    assert mcp_server.as_reply([item], 5)['events'][0]['text'] == '[SENSITIVE_CONTENT_FILTERED]'
