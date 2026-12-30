import os
import pytest


def test_health(client):
    assert client.get('/health').status_code == 200


def test_create_and_read_event(client):
    created = client.post('/api/events', json={'event_type': 'test', 'task_id': 'task-1', 'status': 'completed'})
    assert created.status_code == 201

    listed = client.get('/api/events?task_id=task-1').get_json()
    assert listed['total'] == 1
    assert listed['events'][0]['status'] == 'completed'


def test_agent_can_start_a_second_session(client):
    first = client.post('/api/sessions', json={'agent_id': 'agent-1'})
    client.put('/api/sessions/agent-1', json={'status': 'completed'})
    second = client.post('/api/sessions', json={'agent_id': 'agent-1'})

    assert first.status_code == second.status_code == 201
    assert second.get_json()['status'] == 'active'
    assert second.get_json()['ended_at'] is None


def test_unknown_exit_code_is_not_a_failure(app, client):
    from extensions import db
    from models_extended import CommandEvent

    with app.app_context():
        db.session.add(CommandEvent(command='echo hi'))
        db.session.commit()

    command = client.get('/api/commands').get_json()['data'][0]
    assert command['exit_code'] is None
    assert command['success'] is None


def test_clipboard_details_include_metadata(app, client):
    from extensions import db
    from models_extended import ClipboardEvent

    with app.app_context():
        event = ClipboardEvent(
            raw_content='hello',
            content_type='text',
            tags='a,b',
            event_metadata={'content': {'content_hash': 'abc'}},
        )
        db.session.add(event)
        db.session.commit()
        event_id = event.id

    details = client.get(f'/api/clipboard/{event_id}/details').get_json()
    assert details['content_analysis']['hash'] == 'abc'
    assert details['basic']['tags'] == ['a', 'b']
    assert details['full_metadata'] == {'content': {'content_hash': 'abc'}}


def test_cors_allows_only_the_dashboard(client):
    allowed = client.get('/health', headers={'Origin': 'http://localhost:3000'})
    blocked = client.get('/health', headers={'Origin': 'http://evil.test'})

    assert allowed.headers.get('Access-Control-Allow-Origin') == 'http://localhost:3000'
    assert 'Access-Control-Allow-Origin' not in blocked.headers


def test_semantic_search_ranks_by_similarity(app, client, monkeypatch):
    import search
    from extensions import db
    from models_extended import ClipboardEvent

    with app.app_context():
        db.session.add(ClipboardEvent(raw_content='near', embedding=[1.0, 0.1]))
        db.session.add(ClipboardEvent(raw_content='far', embedding=[0.0, 1.0]))
        db.session.commit()
    monkeypatch.setattr(search.embedder, 'generate_embedding', lambda text: [1.0, 0.0])

    response = client.post('/api/search/semantic', json={'query': 'anything'})

    assert response.status_code == 200
    assert [r['event']['content'] for r in response.get_json()['results']] == ['near', 'far']


def test_timestamps_are_marked_as_utc(client):
    client.post('/api/events', json={'event_type': 'test', 'task_id': 'utc'})

    event = client.get('/api/events?task_id=utc').get_json()['events'][0]
    assert event['timestamp'].endswith('Z')


def test_failed_summaries_do_not_block_newer_events(app):
    from extensions import db
    from llm_processor import ProcessingQueue
    from models_extended import ClipboardEvent

    with app.app_context():
        db.session.query(ClipboardEvent).delete()
        db.session.add_all([ClipboardEvent(raw_content=f'note {n}') for n in range(3)])
        db.session.commit()
        queue = ProcessingQueue(db)
        queue.processor.generate_summary = lambda content, content_type: '' if content == 'note 0' else 'sum'
        queue.processor.extract_tags = lambda content, summary: []
        queue.processor.analyze_sentiment = lambda content: {}

        first = queue.process_unprocessed_events(limit=1)
        second = queue.process_unprocessed_events(limit=1)

        assert first == {'processed': 0, 'failed': 1, 'skipped': 0}
        assert second == {'processed': 1, 'failed': 0, 'skipped': 0}


def test_session_counts_its_events(client):
    client.post('/api/sessions', json={'agent_id': 'counter'})
    client.post('/api/events', json={'event_type': 'info', 'agent_id': 'counter'})
    client.post('/api/events', json={'event_type': 'info', 'agent_id': 'counter'})

    assert client.get('/api/sessions/counter').get_json()['event_count'] == 2


def test_other_host_names_are_refused(client):
    assert client.get('/health', headers={'Host': 'localhost:8000'}).status_code == 200
    assert client.get('/health', headers={'Host': '127.0.0.1:8000'}).status_code == 200
    assert client.get('/health', headers={'Host': 'evil.example:8000'}).status_code == 400


def test_scrub_finds_and_replaces_saved_credentials(app, tmp_path, monkeypatch):
    from agents import ocr_agent
    from extensions import db
    from models_extended import ActivityEvent, ClipboardEvent, CommandEvent, OCRResult
    from scrub import scrub

    monkeypatch.setattr(ocr_agent, 'IMAGE_DIR', str(tmp_path))
    image = tmp_path / 'secret.png'
    image.write_bytes(b'png')
    with app.app_context():
        clipboard = ClipboardEvent(raw_content='POSTGRES_PASSWORD=x', processed_summary='a password',
                                   embedding=[1.0], image_path=str(image),
                                   event_metadata={'content': {'content_hash': 'hash of the secret'}, 'sentiment': 'calm'})
        clean = ClipboardEvent(raw_content='plain words')
        command = CommandEvent(command='export GITHUB_TOKEN=abc')
        window = ActivityEvent(window_title='https://u:pw@example.com', application='Firefox')
        db.session.add_all([clipboard, clean, command, window])
        db.session.flush()
        db.session.add(OCRResult(clipboard_event_id=clipboard.id, extracted_text='POSTGRES_PASSWORD=x'))
        db.session.commit()
        ids = clipboard.id, clean.id, command.id, window.id

        dry = scrub()
        assert db.session.get(ClipboardEvent, ids[0]).raw_content == 'POSTGRES_PASSWORD=x'
        assert image.exists()

        applied = scrub(apply=True)
        assert dry == applied
        assert ids[0] in applied['clipboard'] and ids[1] not in applied['clipboard']
        assert ids[2] in applied['commands'] and ids[3] in applied['activity']

        saved = db.session.get(ClipboardEvent, ids[0])
        assert saved.raw_content == '[SENSITIVE_CONTENT_FILTERED]'
        assert saved.processed_summary is None and saved.embedding is None and saved.image_path is None
        assert 'content_hash' not in saved.event_metadata['content'] and 'sentiment' not in saved.event_metadata
        assert saved.ocr_results[0].extracted_text == '[SENSITIVE_CONTENT_FILTERED]'
        assert db.session.get(ClipboardEvent, ids[1]).raw_content == 'plain words'
        assert db.session.get(CommandEvent, ids[2]).command == '[SENSITIVE_CONTENT_FILTERED]'
        assert not image.exists()


def test_delete_event_and_its_image(app, client, tmp_path, monkeypatch):
    from agents import ocr_agent
    from agents.orchestrator import EventOrchestrator
    from extensions import db
    from models_extended import ClipboardEvent, CommandEvent, OCRResult

    monkeypatch.setattr(ocr_agent, 'IMAGE_DIR', str(tmp_path))
    image = tmp_path / 'shared.png'
    image.write_bytes(b'png')
    with app.app_context():
        first = ClipboardEvent(raw_content='one', image_path=str(image))
        second = ClipboardEvent(raw_content='two', image_path=str(image))
        command = CommandEvent(command='ls')
        db.session.add_all([first, second, command])
        db.session.flush()
        db.session.add(OCRResult(clipboard_event_id=first.id, extracted_text='one'))
        db.session.commit()
        ids = first.id, second.id, command.id

    monkeypatch.delenv('DISPLAY', raising=False)
    monkeypatch.delenv('WAYLAND_DISPLAY', raising=False)
    capture = EventOrchestrator(app, db)

    assert client.delete(f'/api/clipboard/{ids[0]}').status_code == 200
    assert client.get(f'/api/clipboard/{ids[0]}/details').status_code == 404
    assert client.get(f'/api/ocr/{ids[0]}').get_json()['data'] == []
    capture.remove_deleted_images()
    assert image.exists()

    assert client.delete(f'/api/clipboard/{ids[1]}').status_code == 200
    capture.remove_deleted_images()
    assert not image.exists()

    assert client.delete(f'/api/commands/{ids[2]}').status_code == 200
    assert client.delete(f'/api/commands/{ids[2]}').status_code == 404
    assert client.delete('/api/nothing/1').status_code == 404


def test_image_outside_the_image_folder_is_never_removed(app, tmp_path, monkeypatch):
    from agents import ocr_agent
    from agents.orchestrator import EventOrchestrator
    from extensions import db
    from models_extended import DeletedImage

    monkeypatch.setattr(ocr_agent, 'IMAGE_DIR', str(tmp_path / 'images'))
    outside = tmp_path / 'keep.png'
    outside.write_bytes(b'png')
    with app.app_context():
        db.session.add(DeletedImage(path=str(outside)))
        db.session.commit()

    monkeypatch.delenv('DISPLAY', raising=False)
    monkeypatch.delenv('WAYLAND_DISPLAY', raising=False)
    EventOrchestrator(app, db).remove_deleted_images()

    assert outside.exists()
    with app.app_context():
        assert DeletedImage.query.count() == 0


def test_images_are_removed_by_name_after_a_move_to_another_machine(app, tmp_path, monkeypatch):
    from agents import ocr_agent
    from extensions import db
    from images import remove_deleted_images
    from models_extended import ClipboardEvent, DeletedImage

    monkeypatch.setattr(ocr_agent, 'IMAGE_DIR', str(tmp_path))
    for name in ('gone.png', 'used.png'):
        (tmp_path / name).write_bytes(b'png')
    with app.app_context():
        event = ClipboardEvent(raw_content='still here', image_path='/home/old/images/used.png')
        db.session.add_all([event, DeletedImage(path='/home/old/images/gone.png'), DeletedImage(path='/other/used.png')])
        db.session.commit()
        remove_deleted_images()
        db.session.delete(event)
        db.session.commit()
    assert sorted(os.listdir(tmp_path)) == ['used.png']


def test_old_events_are_removed_after_retention_days(app, tmp_path, monkeypatch):
    from datetime import datetime, timedelta
    from agents import ocr_agent
    from agents.orchestrator import EventOrchestrator
    from extensions import db
    from models_extended import ActivityEvent, ClipboardEvent, CommandEvent, OCRResult

    monkeypatch.setattr(ocr_agent, 'IMAGE_DIR', str(tmp_path))
    image = tmp_path / 'old.png'
    image.write_bytes(b'png')
    old = datetime.utcnow() - timedelta(days=31)
    with app.app_context():
        old_copy = ClipboardEvent(raw_content='old', image_path=str(image), timestamp=old)
        new_copy = ClipboardEvent(raw_content='new')
        db.session.add_all([old_copy, new_copy, CommandEvent(command='old ls', timestamp=old),
                            ActivityEvent(application='Old', timestamp=old)])
        db.session.flush()
        db.session.add(OCRResult(clipboard_event_id=old_copy.id, extracted_text='old'))
        db.session.commit()
        old_id, new_id = old_copy.id, new_copy.id

    monkeypatch.delenv('DISPLAY', raising=False)
    monkeypatch.delenv('WAYLAND_DISPLAY', raising=False)
    assert EventOrchestrator(app, db).remove_old_events(30) == 3

    with app.app_context():
        assert db.session.get(ClipboardEvent, old_id) is None
        assert db.session.get(ClipboardEvent, new_id) is not None
        assert OCRResult.query.filter_by(clipboard_event_id=old_id).count() == 0
        assert CommandEvent.query.filter_by(command='old ls').count() == 0
        assert ActivityEvent.query.filter_by(application='Old').count() == 0
    assert not image.exists()


def test_keyword_search_covers_all_types_and_old_events(app, client):
    from datetime import datetime, timedelta
    from extensions import db
    from models_extended import ActivityEvent, ClipboardEvent, CommandEvent

    old = datetime.utcnow() - timedelta(days=60)
    with app.app_context():
        db.session.add_all([
            ClipboardEvent(raw_content='zebra notes', timestamp=old),
            ActivityEvent(application='Zebra Browser', window_title='zebra', timestamp=datetime.utcnow()),
            CommandEvent(command='grep zebra file.txt', timestamp=datetime.utcnow() - timedelta(hours=1)),
        ] + [ClipboardEvent(raw_content=f'zebra {i}', timestamp=old - timedelta(days=i)) for i in range(1, 4)])
        db.session.commit()

    response = client.post('/api/search', json={'query': 'zebra', 'limit': 3})
    data = response.get_json()['data']

    assert [r['type'] for r in data] == ['activity', 'command', 'clipboard']
    assert data[2]['summary'] == 'zebra notes'


def test_semantic_search_drops_results_below_min_similarity(app, client, monkeypatch):
    import search
    from extensions import db
    from models_extended import ClipboardEvent

    with app.app_context():
        db.session.add(ClipboardEvent(raw_content='close match', embedding=[0.0, 0.0, 1.0]))
        db.session.add(ClipboardEvent(raw_content='unrelated', embedding=[0.0, 1.0, 0.0]))
        db.session.commit()
    monkeypatch.setattr(search.embedder, 'generate_embedding', lambda text: [0.0, 0.1, 1.0])

    response = client.post('/api/search/semantic', json={'query': 'anything', 'min_similarity': 0.25})

    assert [r['event']['content'] for r in response.get_json()['results']] == ['close match']


def test_keyword_search_sorts_by_time_not_text(app, client):
    from datetime import datetime
    from extensions import db
    from models_extended import ClipboardEvent, CommandEvent

    with app.app_context():
        db.session.add_all([CommandEvent(command='sortcheck older', timestamp=datetime(2026, 5, 1, 12, 0, 0)),
                            ClipboardEvent(raw_content='sortcheck newer', timestamp=datetime(2026, 5, 1, 12, 0, 0, 900000))])
        db.session.commit()

    data = client.post('/api/search', json={'query': 'sortcheck', 'limit': 1}).get_json()['data']

    assert data[0]['summary'] == 'sortcheck newer'


def test_command_list_uses_the_time_commands_ran(app, client):
    from datetime import datetime, timedelta
    from extensions import db
    from models_extended import CommandEvent

    with app.app_context():
        db.session.add(CommandEvent(command='ran yesterday', timestamp=datetime.utcnow() - timedelta(days=1)))
        db.session.commit()

    commands = [e['command'] for e in client.get('/api/commands?hours=1').get_json()['data']]

    assert 'ran yesterday' not in commands


def test_scrub_never_removes_images_outside_the_image_folder(app, tmp_path, monkeypatch):
    from agents import ocr_agent
    from extensions import db
    from models_extended import ClipboardEvent
    from scrub import scrub

    monkeypatch.setattr(ocr_agent, 'IMAGE_DIR', str(tmp_path / 'images'))
    outside = tmp_path / 'notes.png'
    outside.write_bytes(b'png')
    with app.app_context():
        db.session.add(ClipboardEvent(raw_content='API_KEY=outside', image_path=str(outside)))
        db.session.commit()
        scrub(apply=True)

    assert outside.exists()


def test_comma_settings_allow_spaces(monkeypatch):
    from app import env_list

    monkeypatch.setenv('TRUSTED_HOSTS', 'localhost, 127.0.0.1 ,')
    assert env_list('TRUSTED_HOSTS', 'x') == ['localhost', '127.0.0.1']
    monkeypatch.setenv('TRUSTED_HOSTS', '')
    assert env_list('TRUSTED_HOSTS', 'a,b') == ['a', 'b']


def test_scrub_finds_misread_keys_only_in_pictures(app, tmp_path):
    from extensions import db
    from models_extended import ClipboardEvent
    from scrub import scrub

    with app.app_context():
        text = 'glpat -aB3dE5f67hI9'  # Too short for a real one
        rows = [ClipboardEvent(raw_content=text, image_path=str(tmp_path / 'key.png')), ClipboardEvent(raw_content=text)]
        db.session.add_all(rows)
        db.session.commit()
        found = scrub()['clipboard']
        assert rows[0].id in found and rows[1].id not in found
        for row in rows:
            db.session.delete(row)
        db.session.commit()


def test_scrub_handles_metadata_saved_as_text(app):
    from extensions import db
    from models_extended import ClipboardEvent
    from scrub import scrub

    with app.app_context():
        event = ClipboardEvent(raw_content='SECRET=old row', event_metadata='{"activity": {"window": "x"}}')
        db.session.add(event)
        db.session.commit()

        assert event.id in scrub(apply=True)['clipboard']
        assert 'activity' in db.session.get(ClipboardEvent, event.id).event_metadata


def test_searches_survive_odd_rows(app, client, monkeypatch):
    import search
    from extensions import db
    from models_extended import ClipboardEvent

    with app.app_context():
        db.session.add_all([ClipboardEvent(raw_content='zero vector', embedding=[0.0, 0.0, 0.0, 0.0]),
                            ClipboardEvent(raw_content=None, tags='oddrowtag')])
        db.session.commit()
    monkeypatch.setattr(search.embedder, 'generate_embedding', lambda text: [1.0, 0.0, 0.0, 0.0])

    semantic = client.post('/api/search/semantic', json={'query': 'anything'})
    keyword = client.post('/api/search', json={'query': 'oddrowtag'})

    assert semantic.status_code == 200 and 'zero vector' not in str(semantic.get_json())
    assert keyword.status_code == 200 and keyword.get_json()['count'] == 1


def test_failed_summaries_are_tried_again_later(app, monkeypatch):
    import llm_processor
    from extensions import db
    from llm_processor import ProcessingQueue
    from models_extended import ClipboardEvent

    with app.app_context():
        db.session.query(ClipboardEvent).delete()
        db.session.add(ClipboardEvent(raw_content='needs a summary'))
        db.session.commit()
        queue = ProcessingQueue(db)
        ollama_up = False
        queue.processor.generate_summary = lambda content, content_type: 'sum' if ollama_up else ''
        queue.processor.extract_tags = lambda content, summary: []
        queue.processor.analyze_sentiment = lambda content: {}

        assert queue.process_unprocessed_events(limit=1)['failed'] == 1
        ollama_up = True
        assert queue.process_unprocessed_events(limit=1)['processed'] == 0
        monkeypatch.setattr(llm_processor, 'RETRY_AFTER', 0)
        assert queue.process_unprocessed_events(limit=1)['processed'] == 1


def test_summary_is_not_written_over_a_scrubbed_window(app):
    from extensions import db
    from llm_processor import ProcessingQueue
    from models_extended import ClipboardEvent

    with app.app_context():
        event = ClipboardEvent(raw_content='plain note', event_metadata={'activity': {'window': 'API_KEY=abc'}})
        db.session.add(event)
        db.session.commit()
        event_id = event.id
        queue = ProcessingQueue(db)

        def summary_while_scrubbing(content, content_type):
            stored = db.session.get(ClipboardEvent, event_id)
            stored.event_metadata = {'activity': {'window': '[SENSITIVE_CONTENT_FILTERED]'}}
            db.session.commit()
            return 'sum'

        queue.processor.generate_summary = summary_while_scrubbing
        queue.processor.extract_tags = lambda content, summary: ['tag']
        queue.processor.analyze_sentiment = lambda content: {'mood': 'calm'}

        assert queue.process_clipboard_event(event_id)
        saved = db.session.get(ClipboardEvent, event_id).event_metadata
        assert saved['activity']['window'] == '[SENSITIVE_CONTENT_FILTERED]' and saved['sentiment'] == {'mood': 'calm'}


def test_scrub_drops_command_tags_and_clears_embedding(app):
    from sqlalchemy import text
    from extensions import db
    from models_extended import ClipboardEvent, CommandEvent
    from scrub import scrub

    with app.app_context():
        command = CommandEvent(command='export TOKEN=abc', event_metadata='{"command_tags": ["abc"], "shell": "zsh"}')
        copy = ClipboardEvent(raw_content='TOKEN=abc', embedding=[1.0])
        db.session.add_all([command, copy])
        db.session.commit()
        scrub(apply=True)

        assert db.session.get(CommandEvent, command.id).event_metadata == '{"shell": "zsh"}'
        raw = db.session.execute(text('SELECT embedding IS NULL FROM clipboard_events WHERE id = :id'),
                                 {'id': copy.id}).scalar()
        assert raw


def test_keyword_search_matches_words_in_any_order(app, client):
    from extensions import db
    from models_extended import CommandEvent

    with app.app_context():
        db.session.add(CommandEvent(command='docker compose logs backend'))
        db.session.commit()

    found = client.post('/api/search', json={'query': 'backend docker'}).get_json()['data']
    missing = client.post('/api/search', json={'query': 'backend kubectl'}).get_json()['data']

    assert [r['summary'] for r in found] == ['docker compose logs backend'] and missing == []


def test_stats_count_commands_by_when_they_ran(app, client):
    from datetime import datetime, timedelta
    from extensions import db
    from models_extended import CommandEvent

    before = client.get('/api/stats?hours=1').get_json()['counts']['commands']
    with app.app_context():
        db.session.add(CommandEvent(command='old one', timestamp=datetime.utcnow() - timedelta(days=2)))
        db.session.commit()

    assert client.get('/api/stats?hours=1').get_json()['counts']['commands'] == before


def test_commands_from_one_second_stay_in_order(app, client):
    from datetime import datetime
    from extensions import db
    from models_extended import CommandEvent

    second = datetime.utcnow().replace(microsecond=0)
    with app.app_context():
        db.session.add_all([CommandEvent(command=f'same second {n}', timestamp=second) for n in range(3)])
        db.session.commit()

    listed = [e['command'] for e in client.get('/api/commands?search=same+second').get_json()['data']]

    assert listed == ['same second 2', 'same second 1', 'same second 0']


def test_completed_session_count_does_not_change(client):
    client.post('/api/sessions', json={'agent_id': 'finished'})
    client.post('/api/events', json={'event_type': 'info', 'agent_id': 'finished'})
    client.put('/api/sessions/finished', json={'status': 'completed'})
    client.post('/api/events', json={'event_type': 'info', 'agent_id': 'finished'})

    assert client.get('/api/sessions/finished').get_json()['event_count'] == 1


def test_empty_trusted_hosts_keeps_the_default(monkeypatch):
    from app import env_list

    monkeypatch.setenv('TRUSTED_HOSTS', ' , ')
    assert env_list('TRUSTED_HOSTS', 'localhost,127.0.0.1') == ['localhost', '127.0.0.1']


@pytest.mark.parametrize('path', [
    '/api/clipboard?limit=-1', '/api/activity?offset=-5', '/api/commands?hours=99999999999',
    '/api/clipboard?limit=abc', '/api/stats?hours=99999999999', '/api/events?limit=-1',
])
def test_odd_numbers_in_the_address_are_corrected(client, path):
    assert client.get(path).status_code == 200


@pytest.mark.parametrize('path, body, status', [
    ('/api/search', [], 400), ('/api/search', {'query': 5}, 400), ('/api/search', {'query': '\x00'}, 400),
    ('/api/search', {'query': 'a', 'limit': '5', 'hours': 'x'}, 200), ('/api/search', {'query': 'a', 'limit': -3}, 200),
    ('/api/search/semantic', [], 400), ('/api/search/semantic', {'query': 'a', 'min_similarity': 'x'}, 400),
    ('/api/search/keywords', {'keywords': [1]}, 400), ('/api/search/keywords', {'keywords': 'word'}, 200),
    ('/api/search/keywords', {'keywords': 123}, 400), ('/api/search/keywords', {'keywords': {'a': 1}}, 400),
    ('/api/search', {'query': 'a', 'types': 5}, 400), ('/api/search', {'query': 'a', 'types': None}, 200),
    ('/api/events', {'event_type': 'nul\x00here'}, 201),
    ('/api/events', {}, 400), ('/api/events', [], 400), ('/api/sessions', {}, 400),
])
def test_odd_bodies_get_a_clear_answer(client, path, body, status):
    assert client.post(path, json=body).status_code == status


def test_semantic_search_says_when_the_model_is_missing(client, monkeypatch):
    monkeypatch.setattr('search.embedder.generate_embedding', lambda text: None)
    response = client.post('/api/search/semantic', json={'query': 'budget'})
    assert response.status_code == 503
    assert 'model' in response.get_json()['error']


def test_timeline_shows_every_kind_around_a_moment(app, client):
    from datetime import datetime
    from extensions import db
    from models_extended import ActivityEvent, ClipboardEvent, CommandEvent

    def at(minute):
        return datetime(2020, 5, 1, 12, minute)

    rows = [ActivityEvent(window_title='Docs', application='Firefox', timestamp=at(1)),
            ClipboardEvent(raw_content='the error', content_type='text', timestamp=at(5)),
            CommandEvent(command='the fix', working_directory='/repo', exit_code=0, timestamp=at(8)),
            CommandEvent(command='much later', timestamp=at(40))]
    with app.app_context():
        db.session.add_all(rows)
        db.session.commit()

    def shown(query):
        return [item['summary'] for item in client.get(f'/api/timeline?{query}').get_json()['data']]

    assert shown('at=2020-05-01T12:05:00Z') == ['Docs', 'the error', 'the fix']
    assert shown('at=2020-05-01T14:05:00%2B02:00&minutes=3') == ['the error', 'the fix']
    assert shown('at=2020-05-01T12:05:00Z&limit=1') == ['Docs', 'the error']
    assert client.get('/api/timeline?at=nonsense').status_code == 400


def test_copied_image_is_served_only_from_the_image_folder(app, client, tmp_path, monkeypatch):
    from extensions import db
    from models_extended import ClipboardEvent

    images = tmp_path / 'images'
    images.mkdir()
    (images / 'a.png').write_bytes(b'png')
    (tmp_path / 'secret.png').write_bytes(b'secret')
    monkeypatch.setattr('agents.ocr_agent.IMAGE_DIR', str(images))
    # Saved with the path on the host, read from the folder's path in the container
    rows = [ClipboardEvent(raw_content='', image_path=path) for path in
            ('/home/me/images/a.png', str(tmp_path / 'secret.png'), str(images / '..'), None)]
    with app.app_context():
        db.session.add_all(rows)
        db.session.commit()
        ids = [row.id for row in rows]

    responses = [client.get(f'/api/clipboard/{event_id}/image') for event_id in ids + [999999]]
    assert [response.status_code for response in responses] == [200, 404, 404, 404, 404]
    assert responses[0].data == b'png'
    assert responses[0].headers['Cross-Origin-Resource-Policy'] == 'same-origin'


def test_clipboard_kinds_can_be_filtered(app, client):
    from extensions import db
    from models_extended import ClipboardEvent

    with app.app_context():
        if db.engine.dialect.name != 'postgresql':
            pytest.skip('reads JSON the PostgreSQL way; set TEST_DATABASE_URL')
        db.session.add_all([
            ClipboardEvent(raw_content='kind url', content_type='url', event_metadata={'content': {'is_url': True}}),
            ClipboardEvent(raw_content='kind text', content_type='text', event_metadata={'content': {}}),
            ClipboardEvent(raw_content='kind image', content_type='image', event_metadata=None)])
        db.session.commit()

    for kind in ('url', 'text', 'image'):
        found = client.get(f'/api/clipboard?content_type={kind}&search=kind').get_json()['data']
        assert [event['raw_content'] for event in found] == [f'kind {kind}']


def test_semantic_search_finds_commands_and_windows_once(app, client, monkeypatch):
    import search
    from agents.orchestrator import EventOrchestrator
    from extensions import db
    from models_extended import ActivityEvent, CommandEvent

    monkeypatch.setattr('agents.llm_processor.LLMProcessor._check_ollama', lambda self: False)
    orchestrator = EventOrchestrator(app, db)
    vectors = {'git reset --soft HEAD~1': 1.0, 'ls': 0.1, 'Undo a commit - Browser': 0.8}
    # 384 numbers like the real model, so PostgreSQL compares them itself when it can
    def embed(texts):
        return [[vectors.get(text, 0.0), 1 - vectors.get(text, 0.0)] + [0.0] * 382 for text in texts]
    monkeypatch.setattr(orchestrator.llm_processor, 'generate_embeddings', embed)
    monkeypatch.setattr(search.embedder, 'generate_embedding', lambda text: [1.0] + [0.0] * 383)

    with app.app_context():
        rows = [CommandEvent(command=command) for command in ('git reset --soft HEAD~1', 'ls', 'git reset --soft HEAD~1')]
        rows.append(ActivityEvent(window_title='Undo a commit - Browser', application='Browser'))
        for row in rows:
            db.session.add(row)
            db.session.commit()
        newest = rows[2].id
        db.session.commit()  # So what the other session writes is seen here

        orchestrator.embed_new_texts()
        assert orchestrator.embed_new_texts() == 0
        same = CommandEvent.query.filter_by(command='git reset --soft HEAD~1')
        assert [row.embedding is not None for row in same.order_by(CommandEvent.id)] == [False, True]
        db.session.commit()

        # Another one of the same: found without embedding it again, and it is the one shown
        again = CommandEvent(command='git reset --soft HEAD~1')
        db.session.add(again)
        db.session.commit()
        assert orchestrator.embed_new_texts() == 0 and again.id > newest
        newest = again.id
        rows.append(again)
        db.session.commit()

    results = client.post('/api/search/semantic', json={'query': 'undo last commit', 'min_similarity': 0.5}).get_json()['results']
    assert [(result['type'], result['event']['id']) for result in results[:1]] == [('command', newest)]
    assert [result['type'] for result in results] == ['command', 'activity']
    only = client.post('/api/search/semantic', json={'query': 'undo', 'types': ['activity']}).get_json()['results']
    assert {result['type'] for result in only} == {'activity'}

    with app.app_context():
        for row in rows:
            db.session.delete(db.session.merge(row))
        db.session.commit()


def test_scrub_clears_command_embeddings(app):
    from extensions import db
    from models_extended import CommandEvent
    from scrub import scrub

    with app.app_context():
        command = CommandEvent(command='export API_KEY=abc123', embedding=[1.0])
        db.session.add(command)
        db.session.commit()
        scrub(apply=True)
        assert db.session.get(CommandEvent, command.id).embedding is None
        db.session.delete(command)


def test_capture_status_shows_a_pause_and_a_dead_capture(app, client, tmp_path, monkeypatch):
    from datetime import datetime, timedelta
    from agents.orchestrator import EventOrchestrator
    from extensions import db
    from models_extended import CaptureStatus

    def state():
        return client.get('/api/capture').get_json()['state']

    assert state() == 'stopped'
    capture = EventOrchestrator(app, db)
    for reported in ('running', 'paused', 'stopped', 'running'):
        capture.report_status(reported)
        assert state() == reported

    with app.app_context():
        db.session.merge(CaptureStatus(id=1, state='running', seen_at=datetime.utcnow() - timedelta(minutes=5)))
        db.session.commit()
    assert state() == 'stopped'
    with app.app_context():
        db.session.delete(db.session.get(CaptureStatus, 1))
        db.session.commit()


def test_search_by_meaning_within_hours_when_older_events_match_better(app, client, monkeypatch):
    import search
    from datetime import datetime, timedelta
    from extensions import db
    from models_extended import ClipboardEvent, CommandEvent

    monkeypatch.setattr(search.embedder, 'generate_embedding', lambda text: [1.0] + [0.0] * 383)
    exact, close = [1.0] + [0.0] * 383, [1.0, 0.5] + [0.0] * 382
    now = datetime.utcnow()
    with app.app_context():
        saved = [ClipboardEvent(raw_content='meanold', embedding=exact, timestamp=now - timedelta(days=9)) for _ in range(30)]
        saved += [CommandEvent(command=f'meanold {i}', embedding=exact, timestamp=now - timedelta(days=9)) for i in range(30)]
        saved += [ClipboardEvent(raw_content='meannew', embedding=close, timestamp=now),
                  CommandEvent(command='meanrun', working_directory='/recent', timestamp=now),
                  # Saved later but run earlier: a shell that wrote its history when it closed
                  CommandEvent(command='meanrun', working_directory='/before', embedding=close, timestamp=now - timedelta(days=9))]
        db.session.add_all(saved)
        db.session.commit()
        ids = [(type(event), event.id) for event in saved]
        holder, twin = saved[-1].id, saved[-2].id

    def find(**more):
        return client.post('/api/search/semantic', json={'query': 'x', 'limit': 2, **more}).get_json()['results']

    recent = {(r['type'], r['event'].get('command') or r['event'].get('content')): r['event'] for r in find(hours=24)}
    assert len(recent) == 2 and recent[('command', 'meanrun')]['folder'] == '/recent'
    assert find(types=[]) == []

    # The deleted run held the embedding for both
    assert client.delete(f'/api/commands/{holder}').status_code == 200
    assert twin in [r['event']['id'] for r in find(hours=24, types=['commands'])]

    with app.app_context():
        for model, event_id in ids:
            if event_id != holder or model is not CommandEvent:
                db.session.delete(db.session.get(model, event_id))
        db.session.commit()


def test_another_site_cannot_start_anything(client):
    evil = {'Origin': 'https://evil.example', 'Content-Type': 'text/plain'}
    assert client.post('/api/processing/batch', headers=evil).status_code == 403
    assert client.post('/api/processing/batch', headers={'Origin': 'null'}).status_code == 403
    assert client.delete('/api/clipboard/999999', headers={'Origin': 'http://127.0.0.1:3000'}).status_code == 404
    assert client.delete('/api/clipboard/999999').status_code == 404


def test_scrub_clears_a_summary_written_while_it_ran(app, monkeypatch):
    import scrub
    from extensions import db
    from models_extended import ClipboardEvent

    with app.app_context():
        event = ClipboardEvent(raw_content='password=hunter2')
        db.session.add(event)
        db.session.commit()
        original = scrub._scrub_clipboard

        def scrub_during_analysis(row):
            changed = original(row)
            if row.id == event.id:
                # What the analysis thread does, seen by the database but not by this session
                db.session.flush()
                db.session.connection().execute(db.text(
                    "UPDATE clipboard_events SET processed_summary = 'about hunter2', tags = 'hunter2' WHERE id = :id"), {'id': row.id})
            return changed

        monkeypatch.setattr(scrub, '_scrub_clipboard', scrub_during_analysis)
        scrub.scrub(apply=True)
        db.session.expire_all()
        assert (event.raw_content, event.processed_summary, event.tags) == ('[SENSITIVE_CONTENT_FILTERED]', None, None)
        db.session.delete(event)
        db.session.commit()


def test_api_analysis_leaves_filtered_and_finished_copies_alone(app, monkeypatch):
    from extensions import db
    from llm_processor import ProcessingQueue
    from models_extended import ClipboardEvent, CommandEvent

    with app.app_context():
        hidden = ClipboardEvent(raw_content='[SENSITIVE_CONTENT_FILTERED]')
        hidden_command = CommandEvent(command='[SENSITIVE_CONTENT_FILTERED]')
        copy = ClipboardEvent(raw_content='being analysed by capture too')
        db.session.add_all([hidden, hidden_command, copy])
        db.session.commit()
        ids = hidden.id, hidden_command.id, copy.id
        queue = ProcessingQueue(db)

        def capture_is_faster(content, content_type):
            assert '[SENSITIVE' not in content
            if content == 'being analysed by capture too':
                stored = db.session.get(ClipboardEvent, ids[2])
                stored.processed_summary, stored.tags = 'from capture', 'good,tags'
                db.session.commit()
            return 'from the API'

        def no_tags(content, *args, **kwargs):
            assert '[SENSITIVE' not in content
            return []

        monkeypatch.setattr(queue.processor, 'generate_summary', capture_is_faster)
        monkeypatch.setattr(queue.processor, 'extract_tags', no_tags)
        monkeypatch.setattr(queue.processor, 'analyze_sentiment', lambda content: {})
        queue.process_unprocessed_events(limit=1000, event_type='all')
        assert not queue.process_clipboard_event(ids[0]) and not queue.process_command_event(ids[1])

        db.session.expire_all()
        copy = db.session.get(ClipboardEvent, ids[2])
        assert (copy.processed_summary, copy.tags) == ('from capture', 'good,tags')
        assert db.session.get(ClipboardEvent, ids[0]).processed_summary is None
        for model, event_id in ((ClipboardEvent, ids[0]), (CommandEvent, ids[1]), (ClipboardEvent, ids[2])):
            db.session.delete(db.session.get(model, event_id))
        db.session.commit()


def test_api_does_not_analyse_without_the_model(monkeypatch):
    import requests
    from llm_processor import OllamaProcessor

    class Response:
        status_code = 200
        models: list = []

        def json(self):
            return {'models': self.models}

    monkeypatch.setattr(requests, 'get', lambda *a, **k: Response())
    processor = OllamaProcessor(model='some-model')
    assert not processor.is_available() and processor.generate_summary('short') == ''
    Response.models = [{'name': 'some-model:latest'}]
    assert processor.is_available()


def test_api_batch_goes_on_when_a_copy_is_deleted_meanwhile(app, monkeypatch):
    from extensions import db
    from llm_processor import ProcessingQueue
    from models_extended import ClipboardEvent

    with app.app_context():
        copies = [ClipboardEvent(raw_content=f'batch copy {i}', tags='from,capture') for i in range(3)]
        db.session.add_all(copies)
        db.session.commit()
        ids = [copy.id for copy in copies]
        queue = ProcessingQueue(db)

        def summary(content, content_type):
            if content != 'batch copy 0':
                return 'sum'
            ClipboardEvent.query.filter_by(id=ids[0]).delete(synchronize_session=False)
            db.session.commit()
            return ''

        monkeypatch.setattr(queue.processor, 'generate_summary', summary)
        monkeypatch.setattr(queue.processor, 'extract_tags', lambda content, summary: ['api'])
        monkeypatch.setattr(queue.processor, 'analyze_sentiment', lambda content: {})
        queue.process_unprocessed_events(limit=1000)
        db.session.expire_all()
        for event_id in ids[1:]:
            copy = db.session.get(ClipboardEvent, event_id)
            assert (copy.processed_summary, copy.tags) == ('sum', 'from,capture')
            db.session.delete(copy)
        db.session.commit()


def test_commands_of_the_same_second_keep_their_order(app, client):
    from datetime import datetime, timedelta
    from extensions import db
    from models_extended import CommandEvent

    second = datetime.utcnow().replace(microsecond=0) - timedelta(minutes=5)
    # Saved in this order; the update moves the row, as an analysis would, so the table no longer has it
    with app.app_context():
        for step in range(6):
            db.session.add(CommandEvent(command=f'sametime {step}', timestamp=second))
            db.session.commit()
        CommandEvent.query.filter_by(command='sametime 1').update({'exit_code': 0})
        db.session.commit()
    steps = [f'sametime {step}' for step in range(6)]

    def around(at, **more):
        asked = {'at': at.isoformat() + 'Z', 'minutes': 1, 'types': 'commands', **more}
        return [item['text'] for item in client.get('/api/timeline', query_string=asked).get_json()['data']]

    try:
        assert around(second) == around(second + timedelta(seconds=9)) == steps
        assert around(second, limit=2) == steps[:2] and around(second + timedelta(seconds=9), limit=2) == steps[-2:]
        found = client.post('/api/search', json={'query': 'sametime', 'limit': 4}).get_json()['data']
        assert [item['text'] for item in found] == steps[:1:-1]
    finally:
        with app.app_context():
            CommandEvent.query.filter(CommandEvent.command.like('sametime%')).delete(synchronize_session=False)
            db.session.commit()


def test_an_allowed_page_may_be_written_with_a_slash(monkeypatch):
    from app import create_app
    monkeypatch.setenv('CORS_ORIGINS', 'http://localhost:3000/')
    client = create_app('testing').test_client()
    assert client.post('/api/search', json={}, headers={'Origin': 'http://localhost:3000'}).status_code == 400
    assert client.post('/api/search', json={}, headers={'Origin': 'http://elsewhere'}).status_code == 403


def test_scrub_goes_on_when_an_event_is_deleted_meanwhile(app, monkeypatch):
    import scrub
    from extensions import db
    from models_extended import ClipboardEvent

    with app.app_context():
        events = [ClipboardEvent(content_type='text', raw_content=f'password=madeup{i}') for i in range(5)]
        db.session.add_all(events)
        db.session.commit()
        ids = [event.id for event in events]
        real, steps = scrub._scrub_clipboard, scrub._in_steps
        monkeypatch.setattr(scrub, '_in_steps', lambda model, apply: steps(model, apply, step=2))

        def delete_a_later_one(event):
            if event.id == ids[0]:
                ClipboardEvent.query.filter_by(id=ids[3]).delete(synchronize_session=False)
            return real(event)

        monkeypatch.setattr(scrub, '_scrub_clipboard', delete_a_later_one)
        try:
            found = scrub.scrub(apply=True)['clipboard']
            assert [i for i in found if i in ids] == ids[:3] + ids[4:]
            assert ClipboardEvent.query.filter(ClipboardEvent.raw_content.like('password=madeup%')).count() == 0
        finally:
            ClipboardEvent.query.filter(ClipboardEvent.id.in_(ids)).delete(synchronize_session=False)
            db.session.commit()


def test_a_document_pasted_into_the_search_is_refused(client):
    words = [f'w{i}' for i in range(101)]
    for path, body in (('/api/search', {'query': ' '.join(words)}), ('/api/search/keywords', {'keywords': words})):
        refused = client.post(path, json=body)
        assert refused.status_code == 400 and '100 words at most' in refused.get_json()['error']
    assert client.post('/api/search', json={'query': ' '.join(words[:100])}).status_code == 200


@pytest.mark.parametrize('agent_id', ['team/agent-1', 'agent #1', 'what?', '50% done'])
def test_agent_logger_ends_sessions_of_any_name(app, client, monkeypatch, capsys, agent_id):
    import agent_logger

    class Reply:
        def __init__(self, reply):
            self.status_code, self.text, self.json = reply.status_code, reply.text, reply.get_json

    def send(method):
        return lambda url, json, timeout: Reply(client.open(url.removeprefix('http://localhost:8000'), method=method, json=json))

    monkeypatch.setattr(agent_logger.requests, 'post', send('POST'))
    monkeypatch.setattr(agent_logger.requests, 'put', send('PUT'))
    logger = agent_logger.AgentLogger(agent_id=agent_id)
    assert logger.start_session({'goal': 'made up'})
    assert logger.log_error('boom\x00', 'trace\x00back')
    assert logger.end_session() and not capsys.readouterr().out
    session = client.get(f'/api/sessions/{agent_logger.quote(agent_id, safe="")}').get_json()
    assert session['status'] == 'completed' and session['ended_at'] and session['event_count'] == 1
    assert session['info'] == {'goal': 'made up'}
    event = client.get('/api/events', query_string={'agent_id': agent_id}).get_json()['events'][0]
    assert event['message'] == 'boom' and event['data'] == {'traceback': 'traceback'}

    assert not logger.log_event('') and 'event_type is required' in capsys.readouterr().out


def test_a_session_has_an_end_only_when_it_ended(client):
    client.post('/api/sessions', json={'agent_id': 'fails'})
    for status, ended in (('failed', True), ('active', False), ('completed', True)):
        assert bool(client.put('/api/sessions/fails', json={'status': status}).get_json()['ended_at']) == ended


@pytest.mark.skipif('TEST_DATABASE_URL' not in os.environ, reason='needs Postgres')
def test_the_first_request_after_a_database_restart_works(app, client):
    from sqlalchemy import create_engine, text
    from extensions import db

    assert client.get('/api/events').status_code == 200
    with app.app_context():
        other = create_engine(db.engine.url)
    with other.connect() as connection:
        connection.execute(text('SELECT pg_terminate_backend(pid) FROM pg_stat_activity '
                                'WHERE datname = current_database() AND pid <> pg_backend_pid()'))
    other.dispose()
    reply = client.post('/api/events', json={'event_type': 'after'})
    assert reply.status_code == 201, reply.get_json()


def test_text_cut_inside_an_emoji_is_saved_and_searched(app, client):
    from extensions import db
    from models import Event

    body = {'event_type': 'cut', 'message': 'lone \ud83d half 😀', 'metadata': {'part \ud83d': ['\ude00']}}
    assert client.post('/api/events', json=body).status_code == 201
    with app.app_context():
        event = Event.query.filter_by(event_type='cut').one()
        assert event.message == 'lone ? half 😀'
        db.session.delete(event)
        db.session.commit()
    assert client.post('/api/search', json={'query': 'lone \ud83d'}).status_code == 200


def test_the_clipboard_list_is_filtered_by_all_the_card_shows(app, client):
    from extensions import db
    from models_extended import ClipboardEvent

    with app.app_context():
        copy = ClipboardEvent(content_type='text', raw_content='see you there', source_app='Thunderbird-Mail', tags='holiday-plan')
        db.session.add(copy)
        db.session.commit()
        for word, count in [('thunderbird-m', 1), ('holiday-p', 1), ('see you there', 1), ('nothing-like-it', 0)]:
            assert client.get(f'/api/clipboard?search={word}').get_json()['pagination']['total'] == count, word
        db.session.delete(copy)
        db.session.commit()


def test_a_text_copied_often_counts_once_in_the_search_by_meaning(app, client, monkeypatch):
    import search
    from extensions import db
    from models_extended import ClipboardEvent

    monkeypatch.setattr(search.embedder, 'generate_embedding', lambda text: [1.0, 0.0, 0.0])
    with app.app_context():
        copies = [ClipboardEvent(content_type='text', raw_content=text, embedding=embedding) for text, embedding in
                  [('often copied', [1.0, 0.0, 0.0])] * 120 + [('copied once', [0.9, 0.1, 0.0])]]
        db.session.add_all(copies)
        db.session.commit()
        latest = max(copy.id for copy in copies[:-1])
        pictures = [ClipboardEvent(content_type='image', raw_content='often copied', image_path=path,
                                   embedding=[1.0, 0.0, 0.0]) for path in ('/a.png', '/a.png', '/b.png')]
        db.session.add_all(pictures)
        db.session.commit()
        found = client.post('/api/search/semantic', json={'query': 'x', 'limit': 9}).get_json()['results']
        assert [result['event']['id'] for result in found] == [pictures[2].id, pictures[1].id, latest, copies[-1].id]
        for picture in pictures:
            db.session.delete(picture)
        db.session.commit()
        found = client.post('/api/search/semantic', json={'query': 'x', 'limit': 2}).get_json()['results']
        assert [result['event']['content'] for result in found] == ['often copied', 'copied once']
        assert found[0]['event']['id'] == latest
        for copy in copies:
            db.session.delete(copy)
        db.session.commit()


def test_exact_search_shows_the_copied_text_and_the_command_filter_knows_the_folder(app, client):
    from extensions import db
    from models_extended import ClipboardEvent, CommandEvent

    with app.app_context():
        rows = [ClipboardEvent(content_type='text', raw_content='030 5551234 zqelektro', processed_summary='A phone number'),
                CommandEvent(command='ls', working_directory='/home/u/zqvideos')]
        db.session.add_all(rows)
        db.session.commit()
        found = client.post('/api/search', json={'query': 'zqelektro'}).get_json()['data']
        assert [item['summary'] for item in found] == ['030 5551234 zqelektro']
        assert client.get('/api/commands?search=zqvideos').get_json()['pagination']['total'] == 1
        for row in rows:
            db.session.delete(row)
        db.session.commit()


def test_lists_are_filtered_by_words_as_shown_whatever_lies_between_them(app, client):
    from extensions import db
    from models_extended import ActivityEvent, ClipboardEvent, CommandEvent

    text = 'Zoe Example\nOld\tDepot\u00a012b  50% off a_b'
    rows = [ClipboardEvent(content_type='text', raw_content=text), CommandEvent(command=text),
            ActivityEvent(window_title=text, application='editor')]
    with app.app_context():
        db.session.add_all(rows)
        db.session.commit()
        try:
            for path in ('clipboard', 'commands', 'activity'):
                cases = [('example old depot 12b', 1), ('oe exam', 1), ('depot example', 0), ('axb', 0)]
                if db.engine.dialect.name == 'postgresql':  # SQLite knows no backslash before % and _
                    cases += [('12b 50% off a_b', 1), ('50%f', 0), ('off_a', 0)]
                for words, count in cases:
                    reply = client.get(f'/api/{path}', query_string={'search': words}).get_json()
                    assert reply['pagination']['total'] == count, (path, words)
        finally:
            for row in rows:
                db.session.delete(row)
            db.session.commit()
