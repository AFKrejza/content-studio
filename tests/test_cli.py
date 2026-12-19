"""The command line with fake agents and a real checkpoint database."""

import re

import pytest
from test_graph import FakeAgents

from studio import __main__ as cli
from studio import config
from studio.llm import LLMError


@pytest.fixture
def studio(tmp_path, monkeypatch, capsys):
    """Runs the CLI; returns (exit code, output)."""
    monkeypatch.setattr(config, "CHECKPOINT_DB", tmp_path / "runs" / "db.sqlite")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "out")

    def run(*argv, agents=None, answers=()):
        replies = iter(answers)
        monkeypatch.setattr(cli, "ClaudeAgents", lambda: agents or FakeAgents())
        monkeypatch.setattr("builtins.input", lambda _="": next(replies))
        code = cli.main(list(argv))
        captured = capsys.readouterr()
        return code, captured.out + captured.err

    run.out = tmp_path / "out"
    return run


def run_id(output):
    return re.search(r"--resume (\S+)", output)[1]


def test_approve_at_once(studio):
    code, output = studio("topic", "--words", "5-40", answers=["x", "a"])
    assert code == 0 and "Published:" in output and "no problems" in output
    assert [p.name for p in studio.out.iterdir()] == ["cold-weather.md"]


def test_decide_later_then_revise_and_approve(studio):
    code, output = studio("topic", "--words", "5-40", answers=["q"])
    assert code == 0 and "Waiting for approval" in output and not studio.out.exists()
    rid = run_id(output)
    agents = FakeAgents()
    code, output = studio("--resume", rid, agents=agents, answers=["r", "Shorter", "a"])
    assert code == 0 and "Published:" in output
    assert agents.calls[0] == "write sec1"  # research and outline are not repeated
    assert "already finished (published)" in studio("--resume", rid)[1]


def test_failed_run_continues_where_it_stopped(studio):
    class Broken(FakeAgents):
        def edit(self, *args):
            raise LLMError("rate limited")

    code, output = studio("topic", "--words", "5-40", "--auto", agents=Broken())
    assert code == 1 and "rate limited" in output
    agents = FakeAgents()
    code, output = studio("--resume", run_id(output), agents=agents)
    assert code == 0 and "Published:" in output
    assert agents.calls == ["edit", "seo"]  # the edit changed nothing, so nothing is checked again


def test_not_enough_sources(studio):
    code, output = studio("topic", "--auto", agents=FakeAgents(sources=1))
    assert code == 1 and "enough usable sources" in output


def test_bad_arguments(studio):
    assert studio("--resume", "nope")[0] == 2
    for argv in ([], ["topic", "--resume", "x"], ["topic", "--words", "1200-900"]):
        with pytest.raises(SystemExit):
            studio(*argv)
