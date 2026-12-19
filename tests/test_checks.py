import pytest

from studio import checks

CORPUS = [
    {"id": "S1", "url": "u1", "title": "One", "retrieved_at": "2026-12-01",
     "text": "Heat pumps \u201cwork well\u201d at \u221215 \u00b0C.\nEfficiency falls   as it gets colder."},
    {"id": "S2", "url": "u2", "title": "Two", "retrieved_at": "2026-12-01",
     "text": "Norway has the highest share of homes with heat pumps."},
]
BRIEF = {"audience": "homeowners", "tone": "plain", "min_words": 5, "max_words": 20}


def sec(markdown, id_="sec1", heading=""):
    return {"id": id_, "heading": heading, "markdown": markdown}


def claim(sentence, source_ids=("S1",), verdict="supported",
          quote="Efficiency falls as it gets colder", section_id="sec1", suggestion=""):
    return {"section_id": section_id, "sentence": sentence, "claim": sentence,
            "source_ids": list(source_ids), "verdict": verdict, "suggestion": suggestion,
            "evidence": [{"source_id": i, "quote": quote} for i in source_ids]}


def kinds(sections, claims):
    return [p["kind"] for p in checks.fact_problems(sections, claims, CORPUS, "fact_checker", 0)]


@pytest.mark.parametrize("quote, found", [
    ('Heat pumps "work well" at -15 \u00b0C', True),          # quotes, minus sign
    ("\u201cEfficiency falls as it gets colder.\u201d", True),  # line break, spaces, wrapped in quotes
    ("Efficiency rises as it gets colder", False),
    ("Heat pumps ... gets colder", False),                    # no stitched quotes
    ("as it", False),                                         # too short to prove anything
    ("", False),
])
def test_quote_in_source(quote, found):
    assert checks.quote_in_source(quote, CORPUS[0]["text"]) is found


def test_valid_facts_drops_invented_quotes_and_sources():
    good = {"statement": "a", "source_id": "S1", "quote": "Efficiency falls as it gets colder"}
    assert checks.valid_facts([good, {**good, "source_id": "S2"}, {**good, "source_id": "S9"}],
                              CORPUS) == [good]


def test_sentences_keep_markers_with_their_sentence():
    assert checks.sentences("One thing [S1]. Two things.[S2] Three. [S1][S2]\n\nFour") == [
        "One thing [S1].", "Two things [S2].", "Three [S1][S2].", "Four"]


def test_cited_ids_and_word_count():
    assert checks.cited_ids("a [S2], b [S1, S2] [x]") == ["S2", "S1"]
    assert checks.word_count([sec("It's 1,200 well-known words [S1, S2].", heading="A title")]) == 6


def test_clean_report_has_no_problems():
    text = "Efficiency falls in the cold [S1]. This part is only an opinion."
    assert kinds([sec(text)], [claim("Efficiency falls in the cold [S1].")]) == []


def test_marker_after_full_stop_still_counts_as_checked():
    assert kinds([sec("It falls.[S1] Next one.")], [claim("It falls.[S1]")]) == []


@pytest.mark.parametrize("verdict", ["partially_supported", "unsupported", "contradicted"])
def test_verdicts_become_problems(verdict):
    assert kinds([sec("It rises [S1].")], [claim("It rises [S1].", verdict=verdict)]) == [verdict]


def test_fabricated_quote_is_caught():
    assert kinds([sec("It falls [S1].")],
                 [claim("It falls [S1].", quote="It drops by 40 percent")]) == ["unverified_quote"]


def test_every_cited_source_needs_its_own_quote():
    c = claim("It falls [S1, S2].", ("S1", "S2"))  # the quote only appears in S1
    assert kinds([sec("It falls [S1, S2].")], [c]) == ["unverified_quote"]


def test_unknown_source_is_caught():
    assert kinds([sec("It falls [S9].")], [claim("It falls [S9].", ("S9",))]) == ["unknown_source"]


def test_skipped_sentence_is_caught():
    text = "It falls [S1]. Norway leads [S2]."
    assert kinds([sec(text)], [claim("It falls [S1].")]) == ["unchecked_claim"]


def test_claim_without_citation_is_caught():
    assert kinds([sec("It falls.")], [claim("It falls.", ())]) == ["missing_citation"]


def test_claim_in_unknown_section_concerns_the_whole_post():
    c = claim("x", verdict="unsupported", section_id="nope")
    [p] = checks.fact_problems([sec("x")], [c], CORPUS, "fact_checker", 0)
    assert p["section_id"] is None


def test_outline_problems():
    outline = {"title_idea": "t", "sections": [
        {"heading": "", "goal": "", "target_words": 50,
         "claims": [{"text": "c", "source_ids": ["S1", "S7"]}]}]}
    problems = checks.outline_problems(outline, CORPUS, BRIEF)
    assert len(problems) == 2 and "S7" in problems[0] and "50" in problems[1]


def test_edit_problems():
    draft = [sec("one two three four five [S1]")]
    assert checks.edit_problems(draft, draft, BRIEF, 1) == []
    found = checks.edit_problems(draft, [sec("too short [S2]")], BRIEF, 1)
    assert [p["kind"] for p in found] == ["length", "new_source"]


def test_seo_limits():
    seo = {"title": "word " * 20, "meta_description": "d" * 200, "tags": ["a"], "keywords": [],
           "slug": "W\u00e4rmepumpen & K\u00e4lte!"}
    assert len(checks.seo_problems(seo)) == 3
    fixed = checks.enforce_seo_limits(seo, "Fallback")
    assert len(fixed["title"]) <= 60 and fixed["title"].endswith("word\u2026")
    assert len(fixed["meta_description"]) == 155
    assert fixed["slug"] == "warmepumpen-kalte"
    assert checks.normalise_slug("../..") == "post"


def test_commercial_sources_are_dropped_only_if_enough_others_remain():
    corpus = [{"id": "S1", "kind": "commercial"}, {"id": "S2", "kind": "independent"},
              {"id": "S3", "kind": "independent"}]
    assert [s["id"] for s in checks.preferred_sources(corpus, 2)] == ["S2", "S3"]
    assert checks.preferred_sources(corpus, 3) == corpus


def test_missing_citation_is_added_only_with_proof():
    proven = {**claim("It falls in the cold.", ()), "evidence": [
        {"source_id": "S2", "quote": "an invented passage here"},
        {"source_id": "S1", "quote": "Efficiency falls as it gets colder"}]}
    invented = {**claim("It is loud.", ()), "evidence": [{"source_id": "S1", "quote": "they are very loud"}]}
    sections, claims = checks.add_citations([sec("It falls in the cold. It is loud.")], [proven, invented], CORPUS)
    assert sections[0]["markdown"] == "It falls in the cold [S1]. It is loud."
    assert [p["claim"] for p in checks.fact_problems(sections, claims, CORPUS, "fact_checker", 0)] == ["It is loud."]
    wrong = {**proven, "verdict": "contradicted"}
    assert checks.add_citations([sec("It falls in the cold.")], [wrong], CORPUS)[0] == [sec("It falls in the cold.")]
    sections, claims = checks.add_citations([sec("It falls in the cold.")], [proven, proven], CORPUS)
    assert sections == [sec("It falls in the cold [S1].")]  # two claims in one sentence, one marker
    assert checks.fact_problems(sections, claims, CORPUS, "fact_checker", 0) == []
