"""Command line: run the pipeline, show progress and ask for approval.

    python -m studio "topic" --audience "homeowners" --words 900-1200
    python -m studio --resume <run-id>
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import sys
import uuid
from datetime import datetime

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from langsmith import Client, traceable
from langsmith.utils import tracing_is_enabled

from . import config
from .agents import ClaudeAgents
from .graph import build_graph
from .llm import LLMError, cost_usd
from .state import StudioState, initial_state

ACTIONS = {"a": "approve", "r": "revise", "d": "reject"}


def words_range(text: str) -> tuple[int, int]:
    m = re.fullmatch(r"(\d+)-(\d+)", text.strip())
    if not m or not 0 < int(m[1]) < int(m[2]):
        raise argparse.ArgumentTypeError("use a range such as 900-1200")
    return int(m[1]), int(m[2])


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m studio",
                                description="Write a fact-checked blog post about a topic.")
    p.add_argument("topic", nargs="?", help="what the post is about")
    p.add_argument("--audience", default="curious general readers")
    p.add_argument("--tone", default="clear, friendly and factual")
    p.add_argument("--words", type=words_range, default=(900, 1200), metavar="MIN-MAX")
    p.add_argument("--auto", action="store_true",
                   help="no approval: publish if every check passes, otherwise save a draft")
    p.add_argument("--seed-error", action="store_true",
                   help="demo: put a false claim into the first draft")
    p.add_argument("--resume", metavar="RUN_ID", help="continue a paused or failed run")
    args = p.parse_args(argv)
    if bool(args.topic) == bool(args.resume):
        p.error("give either a topic or --resume RUN_ID")
    return args


# --- progress ---------------------------------------------------------------

def describe(node: str, update: dict) -> str:
    problems = update.get("open_problems", [])
    match node:
        case "researcher":
            return f"{len(update['corpus'])} sources, {len(update['facts'])} verified facts"
        case "outliner":
            return f"{len(update['outline']['sections'])} sections"
        case "writer":
            return f"revision {update['revision']}" if update["revision"] else "first draft"
        case "fact_checker" | "final_check":
            kinds = ", ".join(sorted({p["kind"] for p in problems}))
            return f"{len(problems)} problems ({kinds})" if problems else "no problems"
        case "editor":
            return f"pass {update['edit_round']}"
        case "seo_agent":
            return update["seo"]["title"]
        case "human_gate":
            return update["decision"]["action"]
        case _:
            return update.get("output_path", "")


def advance(graph, payload, cfg: dict) -> None:
    """Run until the graph finishes or waits for a human."""
    for step in graph.stream(payload, cfg, stream_mode="updates"):
        for node, update in step.items():
            if node != "__interrupt__":
                print(f"  {node:<13} {describe(node, update)}", flush=True)


def ask(request: dict, run_id: str) -> dict | None:
    """Show the post and return the human's decision, or None to decide later."""
    preview = config.CHECKPOINT_DB.parent / f"{run_id}-preview.md"
    preview.write_text(request["post"], encoding="utf-8")
    print(f"\nReady for approval: {request['seo']['title']}\n"
          f"  read it here  {preview}\n  words         {request['words']}\n"
          f"  cost so far   ${request['cost_usd']:.2f}")
    for p in request["open_problems"]:
        print(f"  OPEN PROBLEM  {p['kind']}: {p['claim'] or p['detail']}")
    if "error" in request:
        print(f"  {request['error']}")
    options = {k: v for k, v in ACTIONS.items() if v in request["allowed"]}
    menu = ", ".join(f"[{k}] {v}" for k, v in options.items()) + ", [q] decide later: "
    while True:
        try:
            key = input(menu).strip().lower()
            if key == "q":
                return None
            if key in options:
                comment = input("What should change? ") if options[key] == "revise" else ""
                return {"action": options[key], "comment": comment}
        except EOFError:
            return None


def print_cost(usage: list[dict]) -> None:
    print(f"\n  {'agent':<13} {'calls':>5} {'input':>9} {'cached':>9} {'output':>8} {'USD':>7}")
    for agent in dict.fromkeys(u["agent"] for u in usage):
        rows = [u for u in usage if u["agent"] == agent]
        print(f"  {agent:<13} {len(rows):>5} {sum(u['input'] + u['cache_write'] for u in rows):>9,} "
              f"{sum(u['cache_read'] for u in rows):>9,} {sum(u['output'] for u in rows):>8,} "
              f"{cost_usd(rows):>7.3f}")
    print(f"  {'total':<13} {cost_usd(usage):>50.3f}")


# --- run --------------------------------------------------------------------

def run(graph, run_id: str, start: StudioState | None) -> StudioState:
    """One session: everything in here, including a decision made at once, is one trace."""
    cfg = {"configurable": {"thread_id": run_id}}
    if start is not None or not graph.get_state(cfg).interrupts:
        advance(graph, start, cfg)  # None continues a failed run after its last finished step
    while waiting := graph.get_state(cfg).interrupts:
        answer = ask(waiting[0].value, run_id)
        if answer is None:
            break
        advance(graph, Command(resume=answer), cfg)
    return graph.get_state(cfg).values


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")  # the Windows console default is not
    config.CHECKPOINT_DB.parent.mkdir(parents=True, exist_ok=True)

    run_id = args.resume or f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}"
    start = None
    if not args.resume:
        brief = {"audience": args.audience, "tone": args.tone,
                 "min_words": args.words[0], "max_words": args.words[1]}
        start = initial_state(args.topic, brief, args.auto, args.seed_error)

    conn = sqlite3.connect(config.CHECKPOINT_DB, check_same_thread=False)
    tracing = tracing_is_enabled()
    trace_errors: list[Exception] = []
    client = Client(tracing_error_callback=trace_errors.append) if tracing else None
    hint = f"Continue with: python -m studio --resume {run_id}"
    try:
        graph = build_graph(ClaudeAgents(), SqliteSaver(conn), config.OUTPUT_DIR)
        if args.resume:
            snapshot = graph.get_state({"configurable": {"thread_id": run_id}})
            if not snapshot.values:
                print(f"There is no run {run_id}.", file=sys.stderr)
                return 2
            if not snapshot.next:
                print(f"Run {run_id} is already finished ({snapshot.values['status']}).")
                return 0
        print(f"Run {run_id}")
        traced = traceable(name="content-studio", client=client,
                           metadata={"session_id": run_id},
                           process_inputs=lambda i: {"run_id": i["run_id"],
                                                     "topic": (i["start"] or {}).get("topic")},
                           process_outputs=lambda o: {k: (o or {}).get(k) for k in
                                                      ("status", "revision", "final_post")})(run)
        state = traced(graph=graph, run_id=run_id, start=start)
    except LLMError as exc:
        print(f"\nStopped: {exc}\n{hint}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print(f"\nInterrupted. {hint}", file=sys.stderr)
        return 130
    finally:
        conn.close()
        if client:
            client.flush()
        if trace_errors:
            print(f"\nWARNING: LangSmith did not accept the trace: {trace_errors[0]}", file=sys.stderr)

    print_cost(state["usage"])
    status = state["status"]
    if status == "running":
        print(f"\nWaiting for approval. {hint}")
    elif status == "not_enough_sources":
        print("\nStopped: the researcher did not find enough usable sources. Try a broader topic.")
        return 1
    else:
        print(f"\n{status.capitalize()}: {state['output_path']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
