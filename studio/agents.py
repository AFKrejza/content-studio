"""The six agents. Each method builds one agent's input, calls Claude and returns
plain data. The instructions are in prompts/*.md."""

from __future__ import annotations

import html
import json
import re
from datetime import date, datetime, timezone
from functools import cache
from urllib.parse import urlparse

from . import config
from .llm import ClaudeLLM, block
from .checks import word_count
from .schemas import EditedPost, FactCheckReport, Outline, SeoData, SourceFacts
from .state import Problem, Section, Source, StudioState

PAGE_METADATA = re.compile(r"\A---\n.*?\n---\n", re.DOTALL)
# The modified date is no use: some sites renew it without touching the text.
PUBLISHED = re.compile(r"^\S*published_time: (\d{4}-\d\d-\d\d)", re.MULTILINE)
MIN_SOURCE_CHARS = 500  # less than this is a cookie banner or an error page

WEB_TOOLS = [
    # "direct" turns off dynamic filtering: the pages come back whole, as one result each.
    {"type": "web_search_20260318", "name": "web_search", "max_uses": 5, "allowed_callers": ["direct"]},
    {"type": "web_fetch_20260318", "name": "web_fetch", "max_uses": 10, "allowed_callers": ["direct"],
     "max_content_tokens": 8000},
]

SEEDED_ERROR = "The first official study of this question was published by NASA in 1962 [{source}]."


class ClaudeAgents:
    def __init__(self, llm: ClaudeLLM | None = None):
        self.llm = llm or ClaudeLLM()

    def drain_usage(self) -> list[dict]:
        return self.llm.drain_usage()

    def research(self, state: StudioState) -> tuple[list[Source], list[dict]]:
        blocks = self.llm.research("researcher", prompt("researcher"), [block(brief_text(state))],
                                   WEB_TOOLS)
        corpus = corpus_from(blocks)
        if len(corpus) < config.MIN_SOURCES:
            return corpus, []
        # One call per source: asked about all sources at once, the model stopped after one fact.
        facts = []
        for source in corpus:
            result = self.llm.parse("researcher", prompt("fact_extractor"),
                                    [block(sources_text([source])), block(brief_text(state))], SourceFacts)
            source["kind"] = result.kind
            source["published"] = source["published"] or result.published
            facts += [{**f.model_dump(), "source_id": source["id"]} for f in result.facts]
        return corpus, facts

    def outline(self, state: StudioState, problems: list[str]) -> dict:
        text = f"{brief_text(state)}\n\n{source_list(state['corpus'])}\n\n{facts_text(state)}"
        if problems:
            text += "\n\nYour last outline had these problems. Avoid them:\n" + bullets(problems)
        return self.llm.parse("outliner", prompt("outliner"), [block(text)], Outline).model_dump()

    def write_section(self, state: StudioState, section: dict, previous: list[Section],
                      current: str | None, problems: list[Problem]) -> str:
        parts = [brief_text(state), f"<outline>\n{as_json(state['outline'])}\n</outline>"]
        if previous:
            parts.append(f"The post so far:\n{sections_text(previous)}")
        if current is None:
            parts.append(f"Write section {section['id']} in about {section['target_words']} words.")
        else:
            parts.append(f"Revise section {section['id']}.\n\n<current_text>\n{current}\n</current_text>\n\n"
                         f"Problems to fix:\n{problems_text(problems)}")
        # The sources come first and never change, so only the first section pays full price for them.
        content = [block(sources_text(state["corpus"]), cache=True), block("\n\n".join(parts))]
        text = self.llm.text("writer", prompt("writer"), content)
        last = state["outline"]["sections"][-1]["id"]
        if state.get("seed_error") and current is None and section["id"] == last:
            text += " " + SEEDED_ERROR.format(source=state["corpus"][0]["id"])
        return text

    def check_facts(self, state: StudioState, sections: list[Section]) -> list[dict]:
        content = [block(sources_text(state["corpus"]), cache=True),
                   block(f"Today is {date.today().isoformat()}. Check these sections of the post:\n"
                         f"{sections_text(sections)}")]
        report = self.llm.parse("fact_checker", prompt("fact_checker"), content, FactCheckReport)
        return [c.model_dump() for c in report.claims]

    def edit(self, state: StudioState, sections: list[Section], problems: list[Problem]) -> list[Section]:
        text = (f"{brief_text(state)}\n\nVerified facts, for reference:\n{facts_text(state)}\n\n"
                f"The post:\n{sections_text(sections)}")
        too_long = word_count(sections) - (state["brief"]["min_words"] + state["brief"]["max_words"]) // 2
        if word_count(sections) > state["brief"]["max_words"]:
            text += f"\n\nThe post is too long. Cut about {too_long} words."
        if problems:
            text += f"\n\nOpen problems to solve:\n{problems_text(problems)}"
        post = self.llm.parse("editor", prompt("editor"), [block(text)], EditedPost)
        return [s.model_dump() for s in post.sections]

    def seo(self, state: StudioState, problems: list[str]) -> dict:
        text = f"{brief_text(state)}\n\nThe post:\n{sections_text(state['edited'])}"
        if problems:
            text += "\n\nYour last answer had these problems. Avoid them:\n" + bullets(problems)
        return self.llm.parse("seo", prompt("seo"), [block(text)], SeoData).model_dump()


# --- research results -------------------------------------------------------

def corpus_from(blocks: list) -> list[Source]:
    """Sources from the pages Claude fetched. Failed fetches, PDFs, near-empty pages and
    duplicates are left out."""
    titles = {r.url: r.title for b in blocks if b.type == "web_search_tool_result"
              and isinstance(b.content, list) for r in b.content}
    corpus: list[Source] = []
    for b in blocks:
        if b.type != "web_fetch_tool_result" or b.content.type != "web_fetch_result":
            continue
        page, source = b.content, b.content.content.source
        if source.type != "text" or any(s["url"] == page.url for s in corpus):
            continue
        metadata = PAGE_METADATA.match(source.data)
        published = PUBLISHED.search(metadata[0]) if metadata else None
        body = PAGE_METADATA.sub("", source.data).strip()
        if len(body) < MIN_SOURCE_CHARS:
            continue
        corpus.append({
            "id": f"S{len(corpus) + 1}", "url": page.url,
            "title": page.content.title or titles.get(page.url) or urlparse(page.url).netloc,
            "retrieved_at": page.retrieved_at or datetime.now(timezone.utc).isoformat(),
            "published": published[1] if published else "", "kind": "commercial", "text": body})
    return corpus


# --- prompt building --------------------------------------------------------

@cache
def prompt(name: str) -> str:
    return (config.PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")


def as_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, indent=1)


def bullets(items: list[str]) -> str:
    return "\n".join(f"- {i}" for i in items)


def brief_text(state: StudioState) -> str:
    b = state["brief"]
    return (f"<brief>\nTopic: {state['topic']}\nAudience: {b['audience']}\nTone: {b['tone']}\n"
            f"Length: {b['min_words']} to {b['max_words']} words\n"
            f"Today: {date.today().isoformat()}\n</brief>")


def facts_text(state: StudioState) -> str:
    return f"<facts>\n{as_json(state['facts'])}\n</facts>"


def source_list(corpus: list[Source]) -> str:
    return "<source_list>\n" + as_json([{k: s[k] for k in ("id", "title", "published", "kind")}
                                        for s in corpus]) + "\n</source_list>"


def sources_text(corpus: list[Source]) -> str:
    def one(s: Source) -> str:
        body = s["text"].replace("</source", "< /source")  # a page cannot close its own tag
        return (f'<source id="{s["id"]}" title="{html.escape(s["title"])}" '
                f'url="{html.escape(s["url"])}" published="{html.escape(s["published"] or "unknown")}">\n{body}\n</source>')
    return "\n\n".join(one(s) for s in corpus)


def sections_text(sections: list[Section]) -> str:
    return "\n\n".join(f'<section id="{s["id"]}" heading="{html.escape(s["heading"], quote=True)}" '
                       f'words="{word_count([s])}">\n'
                       f'{s["markdown"]}\n</section>' for s in sections)


def problems_text(problems: list[Problem]) -> str:
    return as_json([{k: p[k] for k in ("section_id", "kind", "claim", "detail", "suggestion") if p[k]}
                    for p in problems])
