"""Deterministic checks on what the agents return. Pure functions, no model calls."""

from __future__ import annotations

import re
import unicodedata

from .state import Brief, Problem, Section, Source

MARKER = re.compile(r"\[(S\d+(?:\s*,\s*S\d+)*)\]")
_MARKERS_AFTER_STOP = re.compile(rf"([.!?])\s*((?:{MARKER.pattern}\s?)+)(?=\s|$)")
_SENTENCE_END = re.compile(r"(?:(?<=[.!?])|(?<=[.!?][\"')\u201d]))\s+(?=[^\sa-z])|\n+")
_CHARS = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
                        "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-",
                        "\u2014": "-", "\u2212": "-", "\u00ad": None, "\u200b": None,
                        "*": None, "`": None})

MIN_QUOTE_WORDS = 3
TITLE_MAX = 60
DESCRIPTION_MAX = 155


# --- text helpers -----------------------------------------------------------

def normalise(text: str) -> str:
    """Make two copies of a passage comparable: same quotes, dashes, spaces and case."""
    text = unicodedata.normalize("NFKC", text).translate(_CHARS)
    return " ".join(text.split()).casefold()


def cited_ids(text: str) -> list[str]:
    """Source ids in order of first appearance: 'a [S2], b [S1, S2]' -> ['S2', 'S1']."""
    ids = [i.strip() for group in MARKER.findall(text) for i in group.split(",")]
    return list(dict.fromkeys(ids))


def sentences(markdown: str) -> list[str]:
    """Split into sentences. Markers written after the full stop stay with their sentence."""
    text = _MARKERS_AFTER_STOP.sub(lambda m: f" {m[2].strip()}{m[1]}", markdown)
    return [s.strip() for s in _SENTENCE_END.split(text) if s.strip()]


def word_count(sections: list[Section]) -> int:
    text = " ".join(f"{s['heading']} {s['markdown']}" for s in sections)
    text = MARKER.sub("", text)
    text = re.sub(r"\]\([^)]*\)", "]", text)  # link targets are not words
    return len(re.findall(r"\w+(?:[-'\u2019.,]\w+)*", text))


def quote_in_source(quote: str, source_text: str) -> bool:
    wanted = normalise(quote).strip(" \"'")
    return len(wanted.split()) >= MIN_QUOTE_WORDS and wanted in normalise(source_text)


def preferred_sources(corpus: list[Source], enough: int) -> list[Source]:
    """Leave out commercial sources if there are enough independent ones."""
    independent = [s for s in corpus if s["kind"] == "independent"]
    return independent if len(independent) >= enough else corpus


# --- research and outline ---------------------------------------------------

def valid_facts(facts: list[dict], corpus: list[Source]) -> list[dict]:
    """Keep only the facts whose quote really appears in their source."""
    texts = {s["id"]: s["text"] for s in corpus}
    return [f for f in facts if quote_in_source(f["quote"], texts.get(f["source_id"], ""))]


def outline_problems(outline: dict, corpus: list[Source], brief: Brief) -> list[str]:
    problems = []
    if not outline["sections"]:
        problems.append("The outline has no sections.")
    known = {s["id"] for s in corpus}
    for section in outline["sections"]:
        for claim in section["claims"]:
            for sid in claim["source_ids"]:
                if sid not in known:
                    problems.append(f"Unknown source {sid} for claim: {claim['text']}")
    total = sum(s["target_words"] for s in outline["sections"])
    if not brief["min_words"] <= total <= brief["max_words"]:
        problems.append(f"Target words add up to {total}; the brief asks for "
                        f"{brief['min_words']}-{brief['max_words']}.")
    return problems


# --- fact-check -------------------------------------------------------------

def _covers(claim_sentence: str, sentence: str) -> bool:
    a = " ".join(normalise(s) for s in sentences(claim_sentence))
    b = normalise(sentence)
    return bool(a) and (a in b or b in a)


def fact_problems(sections: list[Section], claims: list[dict], corpus: list[Source],
                  stage: str, round_: int) -> list[Problem]:
    """Combine the fact-checker's verdicts with checks of the fact-checker itself."""
    texts = {s["id"]: s["text"] for s in corpus}
    section_ids = {s["id"] for s in sections}
    problems: list[Problem] = []

    def add(section_id, kind, claim, detail, suggestion=""):
        problems.append({"stage": stage, "round": round_, "section_id": section_id, "kind": kind,
                         "claim": claim, "detail": detail, "suggestion": suggestion})

    for c in claims:
        where = c["section_id"] if c["section_id"] in section_ids else None
        if c["verdict"] != "supported":
            add(where, c["verdict"], c["claim"], f"Sentence: {c['sentence']}", c["suggestion"])
            continue
        if not c["source_ids"]:
            add(where, "missing_citation", c["claim"], f"Sentence: {c['sentence']}",
                c["suggestion"] or "Cite a source or remove the claim.")
        proven = {e["source_id"] for e in c["evidence"]
                  if quote_in_source(e["quote"], texts.get(e["source_id"], ""))}
        for sid in c["source_ids"]:
            if sid in texts and sid not in proven:
                add(where, "unverified_quote", c["claim"],
                    f"No quote that really appears in {sid} was given for this claim.",
                    f"Keep closer to the wording of {sid}, or cite another source.")

    for section in sections:
        own = [c for c in claims if c["section_id"] == section["id"]]
        for sentence in sentences(section["markdown"]):
            for sid in cited_ids(sentence):
                if sid not in texts:
                    add(section["id"], "unknown_source", sentence, f"{sid} does not exist.",
                        "Cite an existing source.")
                elif not any(sid in c["source_ids"] and _covers(c["sentence"], sentence) for c in own):
                    add(section["id"], "unchecked_claim", sentence,
                        f"The fact-checker did not check this sentence against {sid}.",
                        "State the claim in one simple sentence.")
    return problems


def add_citations(sections: list[Section], claims: list[dict],
                  corpus: list[Source]) -> tuple[list[Section], list[dict]]:
    """Cite the source of a supported claim that has no citation yet, if the fact-checker
    proved it with a real quote. Saves a round trip to the writer for a missing marker."""
    texts = {s["id"]: s["text"] for s in corpus}
    markdown = {s["id"]: s["markdown"] for s in sections}
    added: dict[tuple[str, str], tuple[str, str]] = {}  # (section, sentence) -> (source, new sentence)
    result = []
    for c in claims:
        sentence, text = c["sentence"].strip(), markdown.get(c["section_id"], "")
        proof = [e["source_id"] for e in c["evidence"]
                 if quote_in_source(e["quote"], texts.get(e["source_id"], ""))]
        if (c["verdict"] == "supported" and not c["source_ids"] and proof and not cited_ids(sentence)
                and sentence[-1:] in (".", "!", "?") and text.count(sentence) == 1):
            cited = f"{sentence[:-1]} [{proof[0]}]{sentence[-1]}"
            markdown[c["section_id"]] = text.replace(sentence, cited)
            added[c["section_id"], sentence] = (proof[0], cited)
        source, cited = added.get((c["section_id"], sentence), ("", ""))
        if c["verdict"] == "supported" and not c["source_ids"] and source in proof:
            c = {**c, "sentence": cited, "source_ids": [source]}
        result.append(c)
    return [{**s, "markdown": markdown[s["id"]]} for s in sections], result


# --- edited post ------------------------------------------------------------

def edit_problems(draft: list[Section], edited: list[Section], brief: Brief,
                  round_: int) -> list[Problem]:
    found = []
    words = word_count(edited)
    if not brief["min_words"] <= words <= brief["max_words"]:
        found.append(("length", f"The post has {words} words; the brief asks for "
                                f"{brief['min_words']}-{brief['max_words']}."))
    before = {i for s in draft for i in cited_ids(s["markdown"])}
    new = sorted({i for s in edited for i in cited_ids(s["markdown"])} - before)
    if new:
        found.append(("new_source", f"The edit added citations the draft did not have: {', '.join(new)}."))
    return [{"stage": "final_check", "round": round_, "section_id": None, "kind": kind,
             "claim": "", "detail": detail, "suggestion": ""} for kind, detail in found]


# --- SEO --------------------------------------------------------------------

def normalise_slug(slug: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", slug).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")[:80].strip("-") or "post"


def seo_problems(seo: dict) -> list[str]:
    problems = []
    for key, limit in (("title", TITLE_MAX), ("meta_description", DESCRIPTION_MAX)):
        if not seo[key].strip():
            problems.append(f"{key} is empty.")
        elif len(seo[key]) > limit:
            problems.append(f"{key} has {len(seo[key])} characters; the limit is {limit}.")
    if not 3 <= len(seo["tags"]) <= 8:
        problems.append(f"There are {len(seo['tags'])} tags; use 3 to 8.")
    return problems


def _shorten(text: str, limit: int) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[:limit - 1]
    if text[limit - 1] != " " and " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:-") + "\u2026"


def enforce_seo_limits(seo: dict, fallback_title: str) -> dict:
    return {**seo,
            "title": _shorten(seo["title"].strip() or fallback_title, TITLE_MAX),
            "meta_description": _shorten(seo["meta_description"], DESCRIPTION_MAX),
            "tags": seo["tags"][:8],
            "slug": normalise_slug(seo["slug"] or seo["title"] or fallback_title)}
