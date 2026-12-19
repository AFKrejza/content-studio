"""ClaudeLLM against a mock HTTP transport: checks the request bodies and how
responses are handled, with no API key."""

import json
from unittest import mock

import anthropic
import httpx2
import pytest
from langsmith import Client
from langsmith.run_helpers import tracing_context

from studio.llm import FALLBACK_BETA, ClaudeLLM, LLMError, block, cost_usd
from studio.schemas import SeoData

SEO = {"title": "T", "meta_description": "D", "tags": ["a"], "keywords": ["k"], "slug": "t"}


def response(*content, model="claude-opus-5-5", stop="end_turn", **usage):
    return {"id": "msg_test", "type": "message", "role": "assistant", "model": model,
            "stop_reason": stop, "stop_sequence": None, "content": list(content),
            "usage": {"input_tokens": 100, "output_tokens": 10, **usage}}


def text(t):
    return {"type": "text", "text": t}


def make_llm(*responses):
    """An LLM that gets these responses in order, and the list of request bodies it sent."""
    queue, sent = list(responses), []

    def handler(request: httpx2.Request) -> httpx2.Response:
        sent.append({**json.loads(request.content), "_beta": request.headers.get("anthropic-beta", "")})
        item = queue.pop(0)
        return item if isinstance(item, httpx2.Response) else httpx2.Response(200, json=item)

    client = anthropic.Anthropic(
        api_key="sk-ant-test", max_retries=0,
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)))
    return ClaudeLLM(client), sent


def test_text_request():
    llm, sent = make_llm(response(text("Hello")))
    assert llm.text("fact_checker", "SYSTEM", [block("corpus", cache=True), block("draft")]) == "Hello"
    body = sent[0]
    assert (body["model"], body["system"]) == ("claude-opus-5-5", "SYSTEM")
    assert body["output_config"] == {"effort": "medium"}
    assert body["fallbacks"] == "default" and FALLBACK_BETA in body["_beta"]
    assert "tool_choice" not in body and "temperature" not in body
    corpus, draft = body["messages"][0]["content"]
    assert corpus["cache_control"] == {"type": "ephemeral"} and "cache_control" not in draft


def test_parse_returns_model_and_keeps_effort():
    llm, sent = make_llm(response(text(json.dumps(SEO)), model="claude-haiku-5-5"))
    assert llm.parse("seo", "s", [block("x")], SeoData) == SeoData(**SEO)
    body = sent[0]
    assert body["output_config"]["effort"] == "low"
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert "fallbacks" not in body  # not available for Haiku


def test_model_override(monkeypatch):
    monkeypatch.setenv("SEO_MODEL", "claude-opus-5-5")
    llm, sent = make_llm(response(text("x")))
    llm.text("seo", "s", [block("x")])
    assert sent[0]["model"] == "claude-opus-5-5" and sent[0]["fallbacks"] == "default"


def test_research_continues_paused_turns():
    paused = response(text("part 1"), stop="pause_turn", server_tool_use={"web_search_requests": 2})
    llm, sent = make_llm(paused, response(text("part 2")))
    tools = [{"type": "web_search_20260318", "name": "web_search"}]
    blocks = llm.research("researcher", "s", [block("topic")], tools)
    assert [b.text for b in blocks] == ["part 1", "part 2"]
    assert [m["role"] for m in sent[1]["messages"]] == ["user", "assistant"]
    assert sent[1]["messages"][1]["content"] == [text("part 1")]
    usage = llm.drain_usage()
    assert [u["searches"] for u in usage] == [2, 0] and llm.drain_usage() == []


@pytest.mark.parametrize("reply, message", [
    (response(stop="refusal"), "declined"),
    (response(text("half"), stop="max_tokens"), "cut off"),
    (httpx2.Response(401, json={"type": "error", "error": {"type": "authentication_error", "message": "x"}}),
     "ANTHROPIC_API_KEY"),
    (httpx2.Response(400, json={"type": "error", "error": {"type": "invalid_request_error", "message": "oops"}}),
     "oops"),
])
def test_failures_become_llm_errors(reply, message):
    llm, _ = make_llm(reply)
    with pytest.raises(LLMError, match=message):
        llm.text("writer", "s", [block("x")])


@pytest.mark.parametrize("reply", [
    response(text('{"title": "T", "meta'), stop="max_tokens"),
    response(stop="refusal"),
])
def test_parse_failures_become_llm_errors(reply):
    llm, _ = make_llm(reply)
    with pytest.raises(LLMError):
        llm.parse("outliner", "s", [block("x")], SeoData)


def test_cost():
    usage = {"model": "claude-opus-5-5", "input": 1_000_000, "output": 100_000,
             "cache_read": 1_000_000, "cache_write": 1_000_000, "searches": 5}
    assert cost_usd([usage]) == pytest.approx(4 + 2 + 0.20 + 5 + 0.05)


def test_calls_are_traced_with_token_usage():
    """create and parse both reach LangSmith; nothing leaves the machine (mock session)."""
    session = mock.MagicMock()
    client = Client(api_url="http://localhost:1", api_key="x", session=session, auto_batch_tracing=False,
                    info={})
    llm, _ = make_llm(response(text("Hello")), response(text(json.dumps(SEO))))
    with tracing_context(enabled=True, client=client):
        llm.text("writer", "s", [block("x")])
        assert llm.parse("outliner", "s", [block("x")], SeoData).title == "T"
    sent = [(c.args[0], json.loads(c.kwargs["data"])) for c in session.request.mock_calls
            if c.args and c.args[0] in ("POST", "PATCH") and c.kwargs.get("data")]
    assert sum(1 for method, _ in sent if method == "POST") == 2
    assert sum('"input_tokens": 100' in json.dumps(run) for _, run in sent) == 2
