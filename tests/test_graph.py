"""The real graph with scripted fake agents: every route, loop limit and the approval gate."""

from pathlib import Path

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from studio.graph import build_graph
from studio.state import initial_state

CFG = {"configurable": {"thread_id": "run1"}}
BRIEF = {"audience": "homeowners", "tone": "plain", "min_words": 5, "max_words": 40}
TRUE = "Efficiency falls in the cold [S1]."
FALSE = "Efficiency rises in the cold [S1]."


class FakeAgents:
    """Writes two sections. Section 2 contains the false claim for the first `bad_drafts`
    drafts, and the editor puts it back in for the first `bad_edits` edits."""

    def __init__(self, bad_drafts=0, bad_edits=0, sources=3, facts=8):
        self.bad_drafts, self.bad_edits = bad_drafts, bad_edits
        self.sources, self.facts = sources, facts
        self.calls: list[str] = []
        self.checked: list[list[str]] = []
        self.seen_problems: list[list[str]] = []

    def research(self, state):
        self.calls.append("research")
        corpus = [{"id": f"S{n}", "url": f"https://x.org/{n}", "title": f"Source {n}",
                   "retrieved_at": "2026-12-01",
                   "published": "", "kind": "independent", "text": "Efficiency falls as it gets colder."}
                  for n in range(1, self.sources + 1)]
        return corpus, [{"statement": "falls", "source_id": "S1", "quote": "Efficiency falls as it gets colder"}] * self.facts

    def outline(self, state, problems):
        self.calls.append("outline")
        return {"title_idea": "Cold", "sections": [
            {"heading": h, "goal": "g", "target_words": 10,
             "claims": [{"text": "c", "source_ids": ["S1", "S99"]}]} for h in ("", "Details")]}

    def write_section(self, state, section, previous, current, problems):
        self.calls.append(f"write {section['id']}")
        self.seen_problems.append([p["kind"] for p in problems])
        if section["id"] == "sec2" and self.calls.count("write sec2") <= self.bad_drafts:
            return FALSE
        return TRUE

    def check_facts(self, state, sections):
        self.calls.append("check")
        self.checked.append([s["id"] for s in sections])
        return [{"section_id": s["id"], "sentence": s["markdown"], "claim": s["markdown"],
                 "source_ids": ["S1"], "suggestion": "",
                 "verdict": "contradicted" if "rises" in s["markdown"] else "supported",
                 "evidence": [{"source_id": "S1", "quote": "Efficiency falls as it gets colder"}]}
                for s in sections]

    def edit(self, state, sections, problems):
        self.calls.append("edit")
        bad = self.calls.count("edit") <= self.bad_edits
        return [{**s, "markdown": FALSE if bad else TRUE} for s in sections]

    def seo(self, state, problems):
        self.calls.append("seo")
        return {"title": "Cold", "meta_description": "d", "tags": ["a", "b", "c"], "keywords": [],
                "slug": "Cold Weather"}

    def drain_usage(self):
        return [{"agent": "x", "model": "claude-opus-5-5", "input": 1000, "output": 0,
                 "cache_read": 0, "cache_write": 0, "searches": 0}]


def run(agents, tmp_path, auto=True):
    graph = build_graph(agents, InMemorySaver(), tmp_path)
    return graph, graph.invoke(initial_state("topic", BRIEF, auto), CFG)


def resume(graph, action, comment=""):
    return graph.invoke(Command(resume={"action": action, "comment": comment}), CFG)


def request_of(state):
    return state["__interrupt__"][0].value


def test_clean_run_is_published(tmp_path):
    agents = FakeAgents()
    _, state = run(agents, tmp_path)
    # The outline cites a source that does not exist, so it is requested twice.
    assert agents.calls == ["research", "outline", "outline", "write sec1", "write sec2", "check",
                            "edit", "seo"]  # the edit changed nothing, so it is not checked again
    assert (state["status"], state["revision"], state["review_notes"]) == ("published", 0, [])
    path = Path(state["output_path"])
    assert path == tmp_path / "cold-weather.md"
    assert path.read_text(encoding="utf-8") == state["final_post"]
    assert "[[1]](https://x.org/1)" in state["final_post"]
    assert state["outline"]["sections"][0]["claims"][0]["source_ids"] == ["S1"]  # S99 removed
    assert len(state["usage"]) == 7  # one entry per agent node


def test_fact_checker_sends_the_post_back_to_the_writer(tmp_path):
    agents = FakeAgents(bad_drafts=1)
    _, state = run(agents, tmp_path)
    # Only the section with the problem is rewritten, and the writer is told what is wrong.
    assert agents.calls[3:8] == ["write sec1", "write sec2", "check", "write sec2", "check"]
    assert agents.seen_problems == [[], [], ["contradicted"]]
    assert agents.checked[:2] == [["sec1", "sec2"], ["sec2"]]  # unchanged text is not checked again
    assert (state["status"], state["revision"], state["open_problems"]) == ("published", 1, [])
    assert [(n["stage"], n["section_id"]) for n in state["review_notes"]] == [("fact_checker", "sec2")]


def test_revision_limit(tmp_path):
    agents = FakeAgents(bad_drafts=99)
    _, state = run(agents, tmp_path)
    assert agents.calls.count("write sec2") == 3  # first draft and two revisions
    assert state["status"] == "published"         # this editor fixed it in the end


def test_final_check_sends_the_post_back_to_the_editor_once(tmp_path):
    agents = FakeAgents(bad_edits=1)
    _, state = run(agents, tmp_path)
    assert agents.calls[-5:] == ["edit", "check", "edit", "check", "seo"]
    assert state["status"] == "published"


def test_auto_mode_never_publishes_open_problems(tmp_path):
    agents = FakeAgents(bad_edits=99)
    _, state = run(agents, tmp_path)
    assert agents.calls.count("edit") == 2
    assert state["status"] == "draft" and "final_post" not in state
    path = Path(state["output_path"])
    assert path.parent == tmp_path / "drafts"
    assert "Open problems" in path.read_text(encoding="utf-8")
    assert not list(tmp_path.glob("*.md"))


@pytest.mark.parametrize("too_few", [{"sources": 2}, {"facts": 7}])
def test_stops_without_enough_sources_or_facts(tmp_path, too_few):
    agents = FakeAgents(**too_few)
    _, state = run(agents, tmp_path)
    assert state["status"] == "not_enough_sources" and agents.calls == ["research"]


def test_gate_waits_and_publishes_on_approval(tmp_path):
    graph, state = run(FakeAgents(), tmp_path, auto=False)
    request = request_of(state)
    assert request["allowed"] == ["approve", "reject", "revise"]
    assert request["words"] == 11 and request["cost_usd"] == pytest.approx(0.028)
    assert list(tmp_path.iterdir()) == []  # nothing is written before approval
    assert resume(graph, "approve")["status"] == "published"


def test_gate_reject_saves_a_draft(tmp_path):
    graph, _ = run(FakeAgents(), tmp_path, auto=False)
    assert resume(graph, "reject")["status"] == "draft"
    assert not list(tmp_path.glob("*.md"))


def test_gate_revise_reaches_the_writer_and_is_limited(tmp_path):
    agents = FakeAgents()
    graph, _ = run(agents, tmp_path, auto=False)
    agents.seen_problems.clear()
    state = resume(graph, "revise", "Add an example")
    assert agents.seen_problems == [["human_comment"]] * 2  # applies to every section
    assert (state["revision"], state["edit_round"]) == (0, 1)  # automatic loops start fresh
    assert [n["detail"] for n in state["review_notes"]] == ["Add an example"]
    state = resume(graph, "revise", "Again")
    assert request_of(state)["allowed"] == ["approve", "reject"]
    assert "error" in request_of(resume(graph, "revise", "Once more"))
    assert resume(graph, "approve")["status"] == "published"


def test_gate_asks_again_after_an_invalid_answer(tmp_path):
    graph, _ = run(FakeAgents(), tmp_path, auto=False)
    assert "Choose" in request_of(resume(graph, "publish!"))["error"]
    assert "Say what" in request_of(resume(graph, "revise"))["error"]
    assert resume(graph, "approve")["status"] == "published"


def test_approval_after_a_restart(tmp_path, caplog):
    """A new connection, graph and agents, as in a new process, continue from the database."""
    db = str(tmp_path / "runs.sqlite")
    out = tmp_path / "out"
    with SqliteSaver.from_conn_string(db) as saver:
        build_graph(FakeAgents(), saver, out).invoke(initial_state("topic", BRIEF), CFG)
    fresh = FakeAgents()
    with SqliteSaver.from_conn_string(db) as saver:
        state = resume(build_graph(fresh, saver, out), "approve")
    assert state["status"] == "published" and fresh.calls == []
    assert "unregistered type" not in caplog.text


def test_unchanged_sections_keep_their_problems(tmp_path):
    """Skipping the check of unchanged text must not hide what is wrong with it."""
    class OnlyFixesFirst(FakeAgents):
        def edit(self, state, sections, problems):
            self.calls.append("edit")
            return [{**s, "markdown": s["markdown"] + " Enjoy."} if s["id"] == "sec1" else s for s in sections]

    agents = OnlyFixesFirst(bad_drafts=99)
    _, state = run(agents, tmp_path)
    assert agents.checked[-1] == ["sec1"]
    assert "contradicted" in [p["kind"] for p in state["open_problems"]] and state["status"] == "draft"


def test_long_first_draft_is_shortened_once(tmp_path):
    class Wordy(FakeAgents):
        def write_section(self, state, section, previous, current, problems):
            text = super().write_section(state, section, previous, current, problems)
            return text if current else "Just an opinion. " * 10 + text

    agents = Wordy()
    run(agents, tmp_path)
    assert agents.seen_problems == [[], ["length"], [], ["length"]]


def test_proven_claims_are_cited_without_asking_the_writer(tmp_path):
    class Uncited(FakeAgents):
        def write_section(self, *args):
            return super().write_section(*args).replace(" [S1]", "")

        def check_facts(self, state, sections):
            return [{**c, "source_ids": ["S1"] if "[S1]" in c["sentence"] else []}
                    for c in super().check_facts(state, sections)]

    agents = Uncited()
    _, state = run(agents, tmp_path)
    assert (state["status"], state["revision"], state["review_notes"]) == ("published", 0, [])
    assert [s["markdown"] for s in state["draft"]] == [TRUE, TRUE]
