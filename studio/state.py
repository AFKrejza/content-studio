"""The state shared by all agents. Values are plain JSON types, so every
checkpoint can be read back without registering custom classes."""

from __future__ import annotations

import operator
from typing import Annotated, Literal, TypedDict


class Brief(TypedDict):
    audience: str
    tone: str
    min_words: int
    max_words: int


class Source(TypedDict):
    id: str
    url: str
    title: str
    retrieved_at: str
    published: str  # YYYY[-MM[-DD]], empty if unknown
    kind: str       # independent or commercial
    text: str


class Section(TypedDict):
    id: str
    heading: str
    markdown: str


class Problem(TypedDict):
    """One thing to fix. `section_id` is None when it concerns the whole post."""
    stage: Literal["writer", "fact_checker", "final_check", "human_gate"]
    round: int
    section_id: str | None
    kind: str
    claim: str
    detail: str
    suggestion: str


class StudioState(TypedDict, total=False):
    # input
    topic: str
    brief: Brief
    auto: bool
    seed_error: bool  # demo: put a false claim into the first draft
    # produced by the agents
    corpus: list[Source]
    facts: list[dict]
    outline: dict
    draft: list[Section]
    edited: list[Section]
    seo: dict
    final_post: str
    # review
    open_problems: list[Problem]
    review_notes: Annotated[list[Problem], operator.add]  # full history
    checked: list[Section]  # the texts that `claims` refers to
    claims: list[dict]      # latest verdict on every claim
    decision: dict
    # bookkeeping
    revision: int
    edit_round: int
    human_revisions: int
    usage: Annotated[list[dict], operator.add]
    status: str
    output_path: str


def initial_state(topic: str, brief: Brief, auto: bool = False,
                  seed_error: bool = False) -> StudioState:
    return {"topic": topic, "brief": brief, "auto": auto, "seed_error": seed_error,
            "open_problems": [], "review_notes": [], "revision": 0, "edit_round": 0,
            "human_revisions": 0, "usage": [], "status": "running"}
