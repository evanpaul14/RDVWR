import json

import pytest
from curl_cffi.requests import models as curl_models

from app import app
from core import fastjson


def test_curl_responses_are_parsed_with_fastjson():
    assert curl_models.loads is fastjson.loads


def test_input_jiter_rejects_still_parses_and_serializes():
    deep = '[' * 500 + ']' * 500
    assert fastjson.dumps(fastjson.loads(deep.encode())) == deep.encode()
    assert fastjson.loads(b'"\\ud800"') == '\ud800'
    assert fastjson.dumps(['\ud800']) == b'["\\ud800"]'


def test_invalid_json_raises_value_error():
    for bad in (b'', b'<html>', b'{"a":'):
        with pytest.raises(ValueError):
            fastjson.loads(bad)


def test_nan_is_never_written():
    with pytest.raises(ValueError):
        fastjson.dumps([float('nan')])


def test_app_json_keeps_key_order_and_handles_non_string_keys():
    assert json.loads(app.json.dumps({'b': 1, 2: 'é'}, sort_keys=True)) == {'b': 1, '2': 'é'}
    assert app.json.dumps({'b': 1, 'a': 2}) == '{"b":1,"a":2}'
