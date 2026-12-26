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


def _response(text=None, stop_reason="end_turn", extra_blocks=None):
    from types import SimpleNamespace

    blocks = list(extra_blocks or [])
    if text is not None:
        blocks.append(SimpleNamespace(type="text", text=text))
    return SimpleNamespace(content=blocks, stop_reason=stop_reason)


class _FakeMessages:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def create(self, **kwargs):
        import copy
        self.calls.append(copy.deepcopy(kwargs))
        return self.responses.pop(0)


def _client_with_responses(responses):
    from types import SimpleNamespace
    from app.llm import AnthropicClient

    client = AnthropicClient.__new__(AnthropicClient)
    client._client = SimpleNamespace(messages=_FakeMessages(responses))
    client._model = "claude-test"
    return client


def test_search_json_repairs_prose_response_without_running_search_again():
    client = _client_with_responses([
        _response("I found a few products, but here is a summary."),
        _response('```json\n{"items": []}\n```'),
    ])

    result = client.search_json(
        "Find current prices", "Items: kettle", ["amazon.in"], location_country="IN"
    )

    assert result == {"items": []}
    assert client._client.messages.calls[0]["tools"][0]["user_location"]["country"] == "IN"
    assert len(client._client.messages.calls) == 2
    assert "tools" in client._client.messages.calls[0]
    assert "tools" not in client._client.messages.calls[1]
    assert client._client.messages.calls[1]["messages"][-1]["role"] == "user"


def test_search_json_preserves_all_paused_search_turns_before_repair():
    client = _client_with_responses([
        _response("Searching the first store", stop_reason="pause_turn"),
        _response("Searching the second store", stop_reason="pause_turn"),
        _response("Search finished. I could not format the result."),
        _response('{"items": [{"name": "Kettle", "price": 1200}]}'),
    ])

    result = client.search_json("Find prices", "Items: Kettle", ["amazon.in", "flipkart.com"])

    assert result["items"][0]["name"] == "Kettle"
    calls = client._client.messages.calls
    assert len(calls) == 4
    # The third search request retains the earlier assistant search turns.
    assert len(calls[2]["messages"]) == 3
    # The formatting retry sees the full search conversation plus its repair prompt.
    assert len(calls[3]["messages"]) == 5
    assert "tools" not in calls[3]


def test_search_json_reports_truncated_search_instead_of_trying_to_parse_it():
    client = _client_with_responses([_response("partial", stop_reason="max_tokens")])

    with pytest.raises(ValueError, match="truncated"):
        client.search_json("Find prices", "Items: Kettle", ["amazon.in"])


def test_search_json_gives_actionable_error_when_repair_also_is_not_json():
    client = _client_with_responses([
        _response("I found the product."),
        _response("I cannot provide JSON."),
    ])

    with pytest.raises(ValueError, match="could not format its findings"):
        client.search_json("Find prices", "Items: Kettle", ["amazon.in"])


def test_search_json_repairs_valid_json_with_wrong_schema():
    client = _client_with_responses([
        _response('{"products": []}'),
        _response('{"items": []}'),
    ])

    assert client.search_json("Find prices", "Items: Kettle", ["amazon.in"]) == {"items": []}
    assert len(client._client.messages.calls) == 2
