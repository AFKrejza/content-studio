"""Paths, limits and model choices. Secrets come from the environment / .env only."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

PROMPTS_DIR = ROOT / "prompts"
OUTPUT_DIR = ROOT / "output"
CHECKPOINT_DB = ROOT / ".runs" / "checkpoints.sqlite"

MIN_SOURCES = 3
MIN_INDEPENDENT = 4      # with this many independent sources, commercial ones are dropped
MIN_FACTS = 8            # with fewer, the writer would have to fill the gaps itself
SECTION_TOLERANCE = 1.2  # a first draft longer than this times its target is shortened once
MAX_REVISIONS = 2        # automatic writer revisions per cycle
MAX_EDITS = 2            # editor passes per cycle: the edit and one retry
MAX_HUMAN_REVISIONS = 2  # times a human can send the post back

MAX_TOKENS = 32000
REQUEST_TIMEOUT = 1200  # seconds; set explicitly, as the SDK otherwise demands streaming above ~21k tokens


@dataclass(frozen=True)
class AgentModel:
    model: str
    effort: str


_DEFAULTS = {
    "researcher": AgentModel("claude-sonnet-5-5", "medium"),
    "outliner": AgentModel("claude-opus-5-5", "medium"),
    "writer": AgentModel("claude-sonnet-5-5", "medium"),
    "fact_checker": AgentModel("claude-opus-5-5", "medium"),
    "editor": AgentModel("claude-opus-5-5", "medium"),
    "seo": AgentModel("claude-haiku-5-5", "low"),
}


def agent_model(agent: str) -> AgentModel:
    """The agent's default, or WRITER_MODEL / WRITER_EFFORT etc. from .env."""
    default = _DEFAULTS[agent]
    prefix = agent.upper()
    return AgentModel(
        os.environ.get(f"{prefix}_MODEL") or default.model,
        os.environ.get(f"{prefix}_EFFORT") or default.effort,
    )


# USD per million tokens: input, output, cache read. Cache writes cost 1.25x input.
# The Haiku cache-read price is an assumption (10% of input).
PRICES = {
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
}
WEB_SEARCH_PRICE = 0.01  # USD per search
