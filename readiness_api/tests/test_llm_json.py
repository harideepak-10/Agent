import pytest

from app.llm import _parse_json


def test_parse_json_with_markdown_fence():
    assert _parse_json('```json\n{"products": []}\n```') == {"products": []}


def test_parse_json_ignores_prose_and_braces_inside_strings():
    raw = r'Result: {"products": [{"name": "Door {mat}", "description": "A \"quoted\" item"}]} done'
    parsed = _parse_json(raw)
    assert parsed["products"][0]["name"] == "Door {mat}"
    assert parsed["products"][0]["description"] == 'A "quoted" item'


def test_parse_json_rejects_truncated_object_with_actionable_error():
    with pytest.raises(ValueError, match="incomplete JSON"):
        _parse_json('{"products": [')
