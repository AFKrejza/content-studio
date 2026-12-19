from datetime import date

from studio import publish

CORPUS = [{"id": f"S{n}", "url": url, "title": title, "retrieved_at": "2026-12-01T10:00:00Z", "text": "",
           "published": "2023-05" if n == 3 else "", "kind": "independent"}
          for n, (url, title) in enumerate([
              ("https://a.org/unused", "Unused"),
              ("https://en.wikipedia.org/wiki/Pump_(device)", "Pump [device]"),
              ("https://c.org/x", "Third")], 1)]
SEO = {"title": 'Heat pumps: a "cold" test', "meta_description": "d", "tags": ["a", "b"],
       "keywords": [], "slug": "heat-pumps"}


def render(*texts):
    sections = [{"id": f"sec{n}", "heading": "" if n == 1 else f"Part {n}", "markdown": t}
                for n, t in enumerate(texts, 1)]
    return publish.render_post(sections, SEO, CORPUS, date(2026, 12, 19))


def test_citations_are_numbered_in_order_of_use():
    post = render("First [S3].", "Second [S2, S3].")
    assert "First [[1]](https://c.org/x)." in post
    assert "Second [[2]](https://en.wikipedia.org/wiki/Pump_%28device%29)[[1]](https://c.org/x)." in post
    assert "1. [Third](https://c.org/x) (published 2023-05, retrieved 2026-12-01)\n2. [Pump \\[device\\]](" in post
    assert "Unused" not in post
    assert "## Part 2\n\nSecond" in post


def test_front_matter_is_escaped():
    lines = render("Text.").splitlines()
    assert lines[0] == "---" and lines[7] == "---"
    assert lines[1] == 'title: "Heat pumps: a \\"cold\\" test"'
    assert 'date: "2026-12-19"' in lines
    assert "## Sources" not in lines


def test_unknown_source_stays_visible():
    assert "Odd [S9]." in render("Odd [S9].")


def test_save_never_overwrites(tmp_path):
    first = publish.save("one", tmp_path / "new", "post")
    second = publish.save("two", tmp_path / "new", "post")
    assert (first.name, second.name) == ("post.md", "post-2.md")
    assert first.read_text(encoding="utf-8") == "one"
