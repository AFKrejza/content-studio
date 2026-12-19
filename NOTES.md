# Build notes

Raw material for the retrospective in the README.

## Before the first real run

- **Search results are encrypted.** The first idea was to check claims against search results. The API only returns their content encrypted, so the researcher has to fetch pages and the corpus is built from those.
- **Citations and JSON schemas exclude each other** in the API. The fact-checker therefore returns quotes as plain fields, and code looks them up in the source.
- **Not every SDK method is traced.** LangSmith's `wrap_anthropic` (0.18) covers `beta.messages.create` and `beta.messages.parse`, but not streaming on the beta endpoint or `messages.parse`. All calls go through the two that work.
- **Pydantic objects in the state** cause a LangGraph warning about unregistered checkpoint types, so the state holds plain dicts.
- **Building the graph with fake agents first** made it possible to test every route and loop limit without paying for model calls.

## From real runs

(nothing yet)
