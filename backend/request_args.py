"""
Read numbers and JSON from a request, so odd input is corrected or refused instead of failing in the database
"""
from typing import Any

from flask import abort, request
from werkzeug.exceptions import HTTPException

MAX_NUMBER = 2**31 - 1
MAX_HOURS = 24 * 365 * 100
MAX_WORDS = 100


def whole(value, default: int, low: int = 0, high: int = MAX_NUMBER) -> int:
    """value as a whole number between low and high, default when it is missing or not a number"""
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError, OverflowError):
        return default


def query_number(name: str, default: int, low: int = 0, high: int = MAX_NUMBER) -> int:
    return whole(request.args.get(name), default, low, high)


def json_object() -> dict:
    """The JSON object in the request body, empty when there is no body. Anything else is a 400."""
    if not request.get_data(cache=True):
        return {}
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400, 'The request body must be a JSON object')
    return _without_nul(data) if b'\\u0000' in request.get_data() else data


def _without_nul(value: Any) -> Any:
    """value without the NUL characters PostgreSQL cannot hold, as in raw output of a tool"""
    if isinstance(value, str):
        return value.replace('\x00', '')
    if isinstance(value, list):
        return [_without_nul(item) for item in value]
    if isinstance(value, dict):
        return {_without_nul(key): _without_nul(item) for key, item in value.items()}
    return value


def text(value) -> str:
    """value when it is text, without the NUL characters PostgreSQL cannot hold; anything else is a 400"""
    if value is not None and not isinstance(value, str):
        abort(400, 'Expected text')
    return (value or '').replace('\x00', '').strip()


def texts(value) -> list:
    """A list of texts, also from one text on its own; anything else is a 400"""
    if isinstance(value, str):
        value = [value]
    if value is not None and not isinstance(value, list):
        abort(400, 'Expected a list of texts')
    return [item for item in map(text, value or []) if item]


def few_words(words: list) -> list:
    """The words, or a 400: a whole document pasted into the search takes the database minutes and gigabytes"""
    if len(words) > MAX_WORDS:
        abort(400, f'Search for {MAX_WORDS} words at most')
    return words


def error_status(error: Exception) -> int:
    """The status an aborted request asked for, 500 for any other error"""
    return error.code or 500 if isinstance(error, HTTPException) else 500
