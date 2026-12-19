"""Turns the finished sections into a Markdown file with numbered inline citations."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from .checks import MARKER, cited_ids
from .state import Problem, Section, Source


def _url(url: str) -> str:
    """Escape characters that would end a Markdown link early."""
    return url.replace(" ", "%20").replace("(", "%28").replace(")", "%29")


def _link_text(text: str) -> str:
    return " ".join(text.split()).replace("[", "\\[").replace("]", "\\]")


def _dates(source: Source) -> str:
    published = f"published {source['published']}, " if source["published"] else ""
    return f"{published}retrieved {source['retrieved_at'][:10]}"


def render_post(sections: list[Section], seo: dict, corpus: list[Source], today: date) -> str:
    body = "\n\n".join((f"## {s['heading']}\n\n" if s["heading"] else "") + s["markdown"].strip()
                       for s in sections)
    sources = {s["id"]: s for s in corpus}
    used = [i for i in cited_ids(body) if i in sources]
    number = {sid: n for n, sid in enumerate(used, 1)}

    def link(match) -> str:
        # An unknown id stays visible as [S9] instead of disappearing silently.
        return "".join(f"[[{number[i]}]]({_url(sources[i]['url'])})" if i in number else f"[{i}]"
                       for i in cited_ids(match[0]))

    # JSON strings and lists are valid YAML, so quotes and colons are escaped correctly.
    meta = {"title": seo["title"], "description": seo["meta_description"], "slug": seo["slug"],
            "date": today.isoformat(), "tags": seo["tags"], "keywords": seo["keywords"]}
    front = "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in meta.items())
    refs = "\n".join(f"{number[i]}. [{_link_text(sources[i]['title'] or sources[i]['url'])}]"
                     f"({_url(sources[i]['url'])}) ({_dates(sources[i])})"
                     for i in used)
    post = f"---\n{front}\n---\n\n# {seo['title']}\n\n{MARKER.sub(link, body)}\n"
    return post + (f"\n## Sources\n\n{refs}\n" if refs else "")


def render_problems(problems: list[Problem]) -> str:
    """Appended to posts that were saved as a draft."""
    if not problems:
        return ""
    lines = [f"- **{p['kind']}**: " + " ".join(x for x in (p["claim"], p["detail"]) if x)
             for p in problems]
    return "\n## Open problems (not for publication)\n\n" + "\n".join(lines) + "\n"


def save(text: str, folder: Path, slug: str) -> Path:
    """Write <slug>.md, or <slug>-2.md and so on. Never overwrites an earlier post."""
    folder.mkdir(parents=True, exist_ok=True)
    n = 1
    while True:
        path = folder / (f"{slug}.md" if n == 1 else f"{slug}-{n}.md")
        try:
            with path.open("x", encoding="utf-8", newline="\n") as f:
                f.write(text)
            return path
        except FileExistsError:
            n += 1
