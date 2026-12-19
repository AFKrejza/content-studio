"""The LangGraph pipeline: nodes, loops and the approval gate.

Nodes decide *when* agents run and check what they return. The agents themselves
are passed in, so tests can run the real graph with scripted fakes.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Callable, Protocol

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from . import checks, config, publish
from .llm import cost_usd
from .state import Problem, Section, Source, StudioState


class Agents(Protocol):
    def research(self, state: StudioState) -> tuple[list[Source], list[dict]]:
        """Return sources and facts."""

    def outline(self, state: StudioState, problems: list[str]) -> dict: ...

    def write_section(self, state: StudioState, section: dict, previous: list[Section],
                      current: str | None, problems: list[Problem]) -> str:
        """Markdown of one section. `current` is the text to revise, None for a first draft."""

    def check_facts(self, state: StudioState, sections: list[Section]) -> list[dict]: ...

    def edit(self, state: StudioState, sections: list[Section],
             problems: list[Problem]) -> list[Section]: ...

    def seo(self, state: StudioState, problems: list[str]) -> dict: ...

    def drain_usage(self) -> list[dict]: ...


def build_graph(agents: Agents, checkpointer=None, output_dir: Path = config.OUTPUT_DIR):

    # --- nodes --------------------------------------------------------------

    def researcher(state: StudioState) -> dict:
        corpus, facts = agents.research(state)
        corpus = checks.preferred_sources(corpus, config.MIN_INDEPENDENT)
        facts = checks.valid_facts(facts, corpus)
        enough = len(corpus) >= config.MIN_SOURCES and len(facts) >= config.MIN_FACTS
        return {"corpus": corpus, "facts": facts,
                "status": "running" if enough else "not_enough_sources"}

    def outliner(state: StudioState) -> dict:
        outline = agents.outline(state, [])
        if problems := checks.outline_problems(outline, state["corpus"], state["brief"]):
            outline = agents.outline(state, problems)
        if not outline["sections"]:
            raise ValueError("the outliner returned no sections")
        known = {s["id"] for s in state["corpus"]}
        sections = [{**s, "id": f"sec{n}",
                     "claims": [{**c, "source_ids": [i for i in c["source_ids"] if i in known]}
                                for c in s["claims"]]}
                    for n, s in enumerate(outline["sections"], 1)]
        return {"outline": {**outline, "sections": sections}}

    def writer(state: StudioState) -> dict:
        old = {s["id"]: s for s in state.get("draft", [])}
        draft: list[Section] = []
        for section in state["outline"]["sections"]:
            mine = [p for p in state["open_problems"] if p["section_id"] in (section["id"], None)]
            current = old.get(section["id"])
            if current and not mine:
                draft.append(current)  # nothing to fix: keep the text exactly as it is
                continue
            text = agents.write_section(state, section, draft,
                                        current["markdown"] if current else None, mine)
            if not current:
                text = shorten(state, section, draft, text)
            draft.append({"id": section["id"], "markdown": text,
                          "heading": current["heading"] if current else section["heading"]})
        return {"draft": draft, "revision": state["revision"] + (1 if old else 0)}

    def shorten(state: StudioState, section: dict, previous: list[Section], text: str) -> str:
        """One more attempt if a new section is much longer than planned."""
        words = checks.word_count([{"id": "", "heading": "", "markdown": text}])
        if words <= section["target_words"] * config.SECTION_TOLERANCE:
            return text
        problem: Problem = {"stage": "writer", "round": 0, "section_id": section["id"], "kind": "length",
                            "claim": "", "detail": f"The section has {words} words; its target is "
                                                   f"{section['target_words']}.",
                            "suggestion": "Keep the most useful facts and cut the rest."}
        return agents.write_section(state, section, previous, text, [problem])

    def check(state: StudioState, sections: list[Section]) -> dict:
        """Check the sections that changed since the last check; keep the other verdicts.
        Missing citations are added where the fact-checker proved the source."""
        known = state.get("checked", [])
        changed = [s for s in sections if s not in known]
        same = {s["id"] for s in sections if s in known}
        claims = [c for c in state.get("claims", []) if c["section_id"] in same]
        if changed:
            claims += [c for c in agents.check_facts(state, changed) if c["section_id"] not in same]
        sections, claims = checks.add_citations(sections, claims, state["corpus"])
        return {"checked": sections, "claims": claims}

    def fact_checker(state: StudioState) -> dict:
        result = check(state, state["draft"])
        problems = checks.fact_problems(result["checked"], result["claims"], state["corpus"],
                                        "fact_checker", state["revision"])
        return {**result, "draft": result["checked"], "open_problems": problems, "review_notes": problems}

    def editor(state: StudioState) -> dict:
        base = state["edited"] if state["edit_round"] else state["draft"]
        result = {s["id"]: s for s in agents.edit(state, base, state["open_problems"])}
        # A section the editor left out keeps its previous text.
        edited = [{**s, **{k: result[s["id"]][k] for k in ("heading", "markdown")}}
                  if s["id"] in result else s for s in base]
        return {"edited": edited, "edit_round": state["edit_round"] + 1}

    def final_check(state: StudioState) -> dict:
        result = check(state, state["edited"])
        edited = result["checked"]
        problems = checks.fact_problems(edited, result["claims"], state["corpus"],
                                        "final_check", state["edit_round"])
        problems += checks.edit_problems(state["draft"], state["edited"], state["brief"],  # before our own citations
                                         state["edit_round"])
        return {**result, "edited": edited, "open_problems": problems, "review_notes": problems}

    def seo(state: StudioState) -> dict:
        data = agents.seo(state, [])
        if problems := checks.seo_problems(data):
            data = agents.seo(state, problems)
        return {"seo": checks.enforce_seo_limits(data, state["outline"]["title_idea"])}

    def human_gate(state: StudioState) -> dict:
        # LangGraph reruns this node from the top on resume: no side effects in here.
        if state["auto"]:
            return {"decision": {"action": "reject" if state["open_problems"] else "approve",
                                 "comment": "automatic"}}
        can_revise = state["human_revisions"] < config.MAX_HUMAN_REVISIONS
        allowed = ["approve", "reject"] + (["revise"] if can_revise else [])
        request = {
            "post": publish.render_post(state["edited"], state["seo"], state["corpus"], date.today()),
            "words": checks.word_count(state["edited"]),
            "seo": state["seo"], "open_problems": state["open_problems"],
            "cost_usd": round(cost_usd(state["usage"]), 4), "allowed": allowed,
        }
        answer = interrupt(request)
        while error := _answer_error(answer, allowed):
            answer = interrupt({**request, "error": error})
        decision = {"action": answer["action"], "comment": (answer.get("comment") or "").strip()}
        if decision["action"] != "revise":
            return {"decision": decision}
        note: Problem = {"stage": "human_gate", "round": state["human_revisions"] + 1,
                         "section_id": None, "kind": "human_comment", "claim": "",
                         "detail": decision["comment"], "suggestion": ""}
        return {"decision": decision, "draft": state["edited"],  # revise what the human read
                "open_problems": [*state["open_problems"], note], "review_notes": [note],
                "human_revisions": state["human_revisions"] + 1,
                # The writer adds 1 for this requested revision; it is not an automatic one.
                "revision": -1, "edit_round": 0}

    def publish_post(state: StudioState) -> dict:
        post = publish.render_post(state["edited"], state["seo"], state["corpus"], date.today())
        path = publish.save(post, output_dir, state["seo"]["slug"])
        return {"final_post": post, "output_path": str(path), "status": "published"}

    def save_draft(state: StudioState) -> dict:
        post = publish.render_post(state["edited"], state["seo"], state["corpus"], date.today())
        path = publish.save(post + publish.render_problems(state["open_problems"]),
                            output_dir / "drafts", state["seo"]["slug"])
        return {"output_path": str(path), "status": "draft"}

    # --- routes -------------------------------------------------------------

    def after_research(state: StudioState) -> str:
        return "outliner" if state["status"] == "running" else END

    def after_fact_check(state: StudioState) -> str:
        revise = state["open_problems"] and state["revision"] < config.MAX_REVISIONS
        return "writer" if revise else "editor"

    def after_final_check(state: StudioState) -> str:
        retry = state["open_problems"] and state["edit_round"] < config.MAX_EDITS
        return "editor" if retry else "seo"

    def after_gate(state: StudioState) -> str:
        return {"approve": "publish", "revise": "writer",
                "reject": "save_draft"}[state["decision"]["action"]]

    # --- wiring -------------------------------------------------------------

    def with_usage(node: Callable[[StudioState], dict]) -> Callable[[StudioState], dict]:
        def run(state: StudioState) -> dict:
            return {**node(state), "usage": agents.drain_usage()}
        return run

    g = StateGraph(StudioState)
    for node in (researcher, outliner, writer, fact_checker, editor, final_check):
        g.add_node(node.__name__, with_usage(node))
    g.add_node("seo_agent", with_usage(seo))  # a node cannot share the name of a state key
    g.add_node("human_gate", human_gate)
    g.add_node("publish", publish_post)
    g.add_node("save_draft", save_draft)

    g.add_edge(START, "researcher")
    g.add_conditional_edges("researcher", after_research, ["outliner", END])
    g.add_edge("outliner", "writer")
    g.add_edge("writer", "fact_checker")
    g.add_conditional_edges("fact_checker", after_fact_check, ["writer", "editor"])
    g.add_edge("editor", "final_check")
    g.add_conditional_edges("final_check", after_final_check,
                            {"editor": "editor", "seo": "seo_agent"})
    g.add_edge("seo_agent", "human_gate")
    g.add_conditional_edges("human_gate", after_gate, ["publish", "writer", "save_draft"])
    g.add_edge("publish", END)
    g.add_edge("save_draft", END)
    # The loops are bounded above; this is only a safety net.
    return g.compile(checkpointer=checkpointer).with_config(recursion_limit=100)


def _answer_error(answer, allowed: list[str]) -> str | None:
    if not isinstance(answer, dict) or answer.get("action") not in allowed:
        return f"Choose one of: {', '.join(allowed)}."
    if answer["action"] == "revise" and not (answer.get("comment") or "").strip():
        return "Say what should be changed."
    return None
