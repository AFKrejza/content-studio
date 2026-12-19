# Build notes

Raw material for the retrospective in the README.

## Before the first real run

- **Search results are encrypted.** The first idea was to check claims against search results. The API only returns their content encrypted, so the researcher has to fetch pages and the corpus is built from those.
- **Citations and JSON schemas exclude each other** in the API. The fact-checker therefore returns quotes as plain fields, and code looks them up in the source.
- **Not every SDK method is traced.** LangSmith's `wrap_anthropic` (0.18) covers `beta.messages.create` and `beta.messages.parse`, but not streaming on the beta endpoint or `messages.parse`. All calls go through the two that work.
- **Pydantic objects in the state** cause a LangGraph warning about unregistered checkpoint types, so the state holds plain dicts.
- **Building the graph with fake agents first** made it possible to test every route and loop limit without paying for model calls.

## From real runs

**Run 1, heat pumps (2026-12-19).** Stopped during the second fact-check because the API credit ran out. $1.03 up to that point, no trace.

- The fact extraction returned 1 fact although the prompt asked for 15 to 30. Everything after it suffered: the outline had 3 claims, and the writer filled the gaps from general knowledge.
- The fact-checker caught that: 12 problems in the first draft, 8 missing citations and 4 unsupported claims.
- Changes: one extraction call per source, a minimum of 8 verified facts before the expensive steps start, and clearer rules for the writer and fact-checker on definitions and everyday knowledge.
- Fetched pages start with a metadata header. It is now removed.
