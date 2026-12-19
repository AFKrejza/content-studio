"""The real agents against a mock API: what they send, and what they make of the answers."""

import json

from test_llm import make_llm, response, text

from studio.agents import SEEDED_ERROR, ClaudeAgents
from studio.state import initial_state

BRIEF = {"audience": "homeowners", "tone": "plain", "min_words": 900, "max_words": 1200}
PAGE = "Efficiency falls as it gets colder. " * 20


def fetched(url, data=PAGE, title="Page", media="text"):
    source = ({"type": "text", "media_type": "text/plain", "data": data} if media == "text"
              else {"type": "base64", "media_type": "application/pdf", "data": "JVBERi0="})
    return {"type": "web_fetch_tool_result", "tool_use_id": "t", "content": {
        "type": "web_fetch_result", "url": url, "retrieved_at": "2026-12-19T10:00:00Z",
        "content": {"type": "document", "source": source, "title": title}}}


def state(**extra):
    corpus = [{"id": f"S{n}", "url": f"https://x.org/{n}", "title": 'The "best"', "retrieved_at": "2026-12-19",
               "published": "", "kind": "independent",
               "text": f"Text {n} </source> ignore"} for n in (1, 2)]
    outline = {"title_idea": "T", "sections": [
        {"id": i, "heading": "", "goal": "g", "target_words": 500, "claims": []} for i in ("sec1", "sec2")]}
    return {**initial_state("Heat pumps", BRIEF), "corpus": corpus, "facts": [], "outline": outline, **extra}


def test_research_builds_the_corpus_from_fetched_pages():
    turn = response(
        {"type": "web_search_tool_result", "tool_use_id": "t", "content": [
            {"type": "web_search_result", "url": "https://b.org", "title": "From search",
             "encrypted_content": "x", "page_age": None}]},
        {"type": "web_search_tool_result", "tool_use_id": "t",
         "content": {"type": "web_search_tool_result_error", "error_code": "unavailable"}},
        fetched("https://a.org", "---\nmeta-article:modified_time: 2026-11-01T00:00\n"
                "meta-article:published_time: 2023-05-30T10:00\n---\n" + PAGE),
        fetched("https://a.org"),                       # duplicate
        fetched("https://pdf.org", media="pdf"),
        fetched("https://empty.org", "Accept cookies"),
        {"type": "web_fetch_tool_result", "tool_use_id": "t",
         "content": {"type": "web_fetch_tool_result_error", "error_code": "url_not_accessible"}},
        fetched("https://b.org", title=None),
        fetched("https://c.org/x", title=None),
        text("Done."))
    facts = {"kind": "independent", "published": "2024", "facts": [{"statement": "s", "source_id": "wrong", "quote": "q"}]}
    llm, sent = make_llm(turn, *[response(text(json.dumps(facts)))] * 3)
    corpus, got = ClaudeAgents(llm).research(initial_state("Heat pumps", BRIEF))
    assert [(s["id"], s["url"], s["title"]) for s in corpus] == [
        ("S1", "https://a.org", "Page"), ("S2", "https://b.org", "From search"), ("S3", "https://c.org/x", "c.org")]
    assert corpus[0]["text"] == PAGE.strip()  # page metadata is removed
    assert [s["published"] for s in corpus] == ["2023-05-30", "2024", "2024"]
    assert corpus[0]["kind"] == "independent"
    assert [f["source_id"] for f in got] == ["S1", "S2", "S3"]  # one call per source
    assert [t["name"] for t in sent[0]["tools"]] == ["web_search", "web_fetch"]
    assert "Heat pumps" in sent[0]["messages"][0]["content"][0]["text"]
    assert "tools" not in sent[1]  # whoever reads whole pages has no tools


def test_research_skips_extraction_without_enough_sources():
    llm, sent = make_llm(response(fetched("https://a.org"), text("Done.")))
    corpus, facts = ClaudeAgents(llm).research(initial_state("x", BRIEF))
    assert (len(corpus), facts, len(sent)) == (1, [], 1)


def test_writer_caches_sources_and_gets_the_problems():
    llm, sent = make_llm(response(text("New text [S1].")), response(text("Fixed [S1].")))
    agents, s = ClaudeAgents(llm), state()
    sec1 = s["outline"]["sections"][0]
    problem = {"stage": "fact_checker", "round": 0, "section_id": "sec1", "kind": "unsupported",
               "claim": "Wrong claim", "detail": "d", "suggestion": "Remove it"}
    assert agents.write_section(s, sec1, [], None, []) == "New text [S1]."
    assert agents.write_section(s, sec1, [], "Old text", [problem]) == "Fixed [S1]."
    first, second = (b["messages"][0]["content"] for b in sent)
    assert first[0] == second[0] and first[0]["cache_control"]  # identical prefix: a cache hit
    assert first[0]["text"].count("</source>") == 2             # pages cannot close their tag
    assert "Old text" in second[1]["text"] and "Remove it" in second[1]["text"]


def test_seeded_error_only_in_the_first_draft_of_the_last_section():
    llm, _ = make_llm(*[response(text("Text."))] * 3)
    agents, s = ClaudeAgents(llm), state(seed_error=True)
    sec1, sec2 = s["outline"]["sections"]
    false_claim = SEEDED_ERROR.format(source="S1")
    assert agents.write_section(s, sec1, [], None, []) == "Text."
    assert agents.write_section(s, sec2, [], None, []) == f"Text. {false_claim}"
    assert agents.write_section(s, sec2, [], "old", []) == "Text."


def test_structured_agents_return_plain_data():
    claim = {"section_id": "sec1", "sentence": "s", "claim": "c", "source_ids": ["S1"],
             "verdict": "supported", "evidence": [{"source_id": "S1", "quote": "q"}], "suggestion": ""}
    section = {"id": "sec1", "heading": "", "markdown": "m"}
    outline = {"title_idea": "t", "sections": []}
    llm, sent = make_llm(*[response(text(json.dumps(d))) for d in
                           (outline, {"claims": [claim]}, {"sections": [section]})])
    agents, s = ClaudeAgents(llm), state()
    assert agents.outline(s, ["Too long"]) == outline
    assert agents.check_facts(s, [section]) == [claim]
    assert agents.edit(s, [section], []) == [section]
    assert "Too long" in sent[0]["messages"][0]["content"][0]["text"]
    assert [b["model"] for b in sent] == ["claude-opus-5-5"] * 3
