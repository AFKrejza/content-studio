"""A whole session, approval included, must arrive in LangSmith as one nested trace.
The LangSmith client has a mock session, so nothing leaves the machine."""

import json
from unittest import mock

from langsmith import Client
from langsmith.run_helpers import tracing_context
from test_cli import studio  # noqa: F401  (fixture)
from test_graph import FakeAgents
from test_llm import make_llm, response, text

from studio import __main__ as cli
from studio.llm import block


class CallingAgents(FakeAgents):
    """Fake agents whose editor really calls the (mocked) Claude API."""

    def edit(self, state, sections, problems):
        llm, _ = make_llm(response(text("ok")))
        llm.text("editor", "s", [block("x")])
        return super().edit(state, sections, problems)


def test_one_session_is_one_trace(studio, monkeypatch):  # noqa: F811
    session = mock.MagicMock()
    client = Client(api_url="http://localhost:1", api_key="x", session=session,
                    auto_batch_tracing=False, info={})
    monkeypatch.setattr(cli, "tracing_is_enabled", lambda: True)
    monkeypatch.setattr(cli, "Client", lambda **_: client)
    with tracing_context(enabled=True, client=client):
        code, output = studio("topic", "--words", "5-40", agents=CallingAgents(), answers=["a"])
    assert code == 0, output

    runs = {}
    for call in session.request.mock_calls:
        if call.args and call.args[0] == "POST" and call.kwargs.get("data"):
            run = json.loads(call.kwargs["data"])
            runs[run["id"]] = run
    roots = [r["name"] for r in runs.values() if not r.get("parent_run_id")]
    assert roots == ["content-studio"]
    assert len({r["trace_id"] for r in runs.values()}) == 1
    names = [r["name"] for r in runs.values()]
    for node in ("researcher", "writer", "fact_checker", "editor", "human_gate", "publish"):
        assert node in names
    [call] = [r for r in runs.values() if r["run_type"] == "llm"]
    parents = []
    while call := runs.get(call.get("parent_run_id")):
        parents.append(call["name"])
    assert "editor" in parents and parents[-1] == "content-studio"
