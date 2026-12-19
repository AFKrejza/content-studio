# Content Studio: implementation plan

A LangGraph pipeline that turns one topic prompt into a cited Markdown blog post. Six Claude agents share one state, the fact-checker can send the draft back to the writer, and a human approves before publishing.

## 1. Decisions

| Question | Choice | Why |
|---|---|---|
| Orchestration | LangGraph (Python) | The loop, shared state, checkpointing and human approval are all built in. It is testable in pytest and diffable in git, unlike an n8n export. |
| Model calls | `anthropic` SDK inside plain node functions | Reuses the wrapper from `../third/agent/llm.py`. No need for `langchain-anthropic`. |
| Sources | Claude's `web_search` + `web_fetch` server tools | No extra search API key. Fetch returns readable page text. |
| Tracing | LangSmith | LangGraph nodes are traced through environment variables; `wrap_anthropic` adds prompts and token usage. Runs can be shared by link. |
| Structured results | Pydantic schemas via `client.beta.messages.parse` | Every agent except the writer and editor returns validated data. |
| Persistence | `SqliteSaver` checkpointer | A run can wait for approval and resume after a restart. |

## 2. Graph

```mermaid
flowchart TD
    T([topic + brief]) --> R[researcher]
    R -->|under 3 usable sources| X([stop: not enough sources])
    R --> O[outliner]
    O --> W[writer]
    W --> F[fact_checker]
    F -->|problems and revisions left| W
    F -->|clean, or limit reached| E[editor]
    E --> C[final_check]
    C -->|problems, first time only| E
    C --> S[seo]
    S --> H{{human_gate}}
    H -->|revise + comment| W
    H -->|approve| P[publish]
    H -->|reject| D([saved as draft])
    P --> Z([output/slug.md])
```

`final_check` runs the fact-checker again on the edited text. Without it, the editor could turn "may reduce" into "reduces" after the check and nobody would notice.

## 3. Shared state (`studio/state.py`)

| Key | Content | Written by |
|---|---|---|
| `topic`, `brief` | Prompt, audience, tone, min/max words | CLI |
| `corpus` | Sources: `id` (S1, S2…), `url`, `title`, `retrieved_at`, `text` | researcher |
| `facts` | Key facts: statement, `source_id`, verbatim quote | researcher |
| `outline` | Title idea, sections (heading, goal, target words, key claims with source ids) | outliner |
| `draft` | Sections by id: heading, Markdown with `[S1]` markers | writer |
| `review_notes` | Append-only history: round, claim, section, verdict, suggested fix | fact_checker, final_check, human_gate |
| `revision`, `edit_round` | Loop counters | writer, editor |
| `edited`, `seo`, `final_post` | Edited text, SEO data, published Markdown | editor, seo, publish |
| `decision` | approve / revise / reject + comment | human_gate |

Store plain dicts (`model_dump()`), not Pydantic objects. LangGraph warns that unregistered types in checkpoints will be blocked in a future version.

## 4. Agents

Prompts live in `prompts/<agent>.md`. Models and effort live in `config.py` and can be overridden in `.env`.

| Agent | Model | Effort | Why |
|---|---|---|---|
| Researcher | `claude-sonnet-5-5` | medium | Reads the most tokens; mostly search and selection |
| Outliner | `claude-opus-5-5` | medium | Short call that decides the quality of everything after it |
| Writer | `claude-sonnet-5-5` | medium | One call per section. Different model from its checker, so they are less likely to share blind spots |
| Fact-checker | `claude-opus-5-5` | high | Hardest judgement in the pipeline |
| Editor | `claude-opus-5-5` | medium | Final prose quality |
| SEO | `claude-haiku-5-5` | low | Small, well-defined task |

**Researcher**
1. Call Claude with `web_search` (max 5 uses) and `web_fetch` (max 8 uses, `max_content_tokens` 8000), both with `allowed_callers: ["direct"]`. Continue on `pause_turn`.
2. Code builds `corpus` from the `web_fetch_tool_result` blocks. Search results cannot be used as evidence because their content is encrypted. PDFs (returned as base64) and failed fetches are skipped.
3. A second, structured call extracts `facts`. Code drops any fact whose quote is not in the source text.

**Outliner**: receives the brief and `facts`. Code checks that every source id exists and that the target words add up to the brief.

**Writer**: writes one section per call, with the outline, the previous sections and the sources that section needs. Every factual sentence ends in a marker such as `[S2]`. In a revision it rewrites only the flagged sections and receives the review notes.

**Fact-checker**
- Receives the corpus (prompt-cached, as it is reused every round) and the draft.
- Returns each factual claim with its section, cited ids, a verbatim supporting quote, a suggested fix, and a verdict: `supported`, `partially_supported`, `unsupported` or `contradicted`.
- Code then verifies the model: the quote must appear in the cited source after whitespace and quote-mark normalisation, every marker must point to a real source, and every sentence with a marker must be covered by a claim. A failed check counts as a problem.

**Editor**: improves style and flow and enforces audience and length. Code counts the words and checks that no new source ids appear.

**SEO**: title (max 60 characters), meta description (max 155), 3–8 tags, keywords, slug. Code enforces the limits and normalises the slug.

### Loop limits

- At most 2 automatic writer revisions, and 1 editor retry after `final_check`.
- If problems remain, the post continues to the gate with the open claims listed.
- With `--auto` (no human), a post with open problems is saved as a draft, never published.
- A human "revise" resets the counters, at most twice.

## 5. Output and approval

`human_gate` calls `interrupt()` and shows the post, word count, SEO data, open claims and cost. Nothing else belongs in that node, because LangGraph reruns it from the top on resume. Writing files happens in `publish`.

`publish` writes `output/<slug>.md` with YAML front matter. Markers become numbered inline links, `[[1]](https://…)`, followed by a Sources list containing only cited sources.

```powershell
python -m studio "topic" --audience "homeowners" --words 900-1200
python -m studio --resume <run-id>     # approve later
python -m studio "topic" --auto        # no human
python -m studio "topic" --seed-error  # demo: inserts a false claim in the first draft
```

## 6. Layout

```
studio/    __main__.py  config.py  state.py  schemas.py  llm.py  graph.py  checks.py  publish.py
           agents/  researcher.py  outliner.py  writer.py  fact_checker.py  editor.py  seo.py
prompts/   one .md per agent
tests/     test_checks.py  test_graph.py  test_llm.py  test_publish.py
examples/  example post, trace link, screenshots
README.md  requirements.txt  .env.example  .gitignore
```

`checks.py` holds all deterministic checks as pure functions, so they can be tested without a model.

## 7. Build order

| # | Step | Done when |
|---|---|---|
| 1 | `git init`, venv, requirements, config, state, schemas | Package imports; `.env` is ignored by git |
| 2 | `llm.py`: adapt the old wrapper, add `parse`, `pause_turn`, refusal handling, LangSmith | Tests pass against a mock transport; one real call appears in LangSmith with token counts |
| 3 | Graph with fake agents, loops, checkpointer, gate | Tests cover: clean pass, one revision, limit reached, final-check retry, approve / revise / reject, resume from a new process |
| 4 | `checks.py` and `publish.py` | Unit tests pass, including a fabricated quote and an unknown source id |
| 5 | Researcher | A real topic yields at least 5 sources with readable text |
| 6 | Outliner, writer, fact-checker | `--seed-error` run: the false claim is flagged, sent back and gone from the next draft |
| 7 | Editor, final check, SEO | Output meets word and character limits |
| 8 | Full runs on 2–3 topics, prompt tuning | One post you would publish, all citations opened and checked by hand |
| 9 | README, trace link, screenshots, retrospective | Section 9 checklist complete |

Building the graph with fake agents first proves the loop before any API money is spent.

## 8. Technical constraints

- **Tracing:** in LangSmith 0.18, `wrap_anthropic` patches `beta.messages.create` and `beta.messages.parse`, but not `messages.parse` or `beta.messages.stream`. Use the first two only, or calls go missing from the trace.
- **One trace per run:** pausing and resuming are two graph invocations. Wrap both in one `@traceable` function. A resume from a new process creates a second trace, linked by `session_id` metadata, so record the example run in one session.
- **Structured output and citations:** the API rejects citations combined with a JSON schema. That is why the fact-checker returns quotes that code verifies. Web search always has citations on, so the research call is separate from the structured extraction call.
- **Model settings:** Opus 5.5 and Sonnet 5.5 reject forced `tool_choice` and `temperature`. Haiku 5.5 has no server-side refusal fallback, so leave out `fallbacks` for the SEO call.
- **Untrusted pages:** fetched text may contain instructions. Put it in delimited source blocks and tell the agents to treat it as data. Only the researcher has tools.
- **Cost:** roughly $1–3 per full run (estimate, to be replaced by measured numbers in the README). Web search costs $10 per 1,000 searches; web fetch only costs tokens.

## 9. Requirements checklist

| Requirement | Covered by |
|---|---|
| Six agents | Section 4 |
| LangGraph, justified in README | Section 1 |
| Shared state: corpus, outline, draft, review notes, final post | Section 3 |
| LangSmith trace, links or screenshots | Steps 2 and 9. Include both, as a link can stop working |
| Fact-checker → writer loop | Section 2; the example trace must show it happening |
| Markdown post with inline citations | Section 5 |
| Human approval (bonus) | `human_gate` |
| Code and prompts in git | Section 6 |
| Example post + trace | `examples/` |
| README: diagram, models per role, retrospective | Step 9. Keep `NOTES.md` while building as material for the retrospective |

If the fact-checker finds nothing to fix in the example run, add a second trace made with `--seed-error` and label it as a demonstration.

## 10. Needed from you

1. A LangSmith account and API key.
2. `ANTHROPIC_API_KEY` in `four/.env` (the one from `third` works).
3. The example topic. Default: "How well do heat pumps work in cold climates?", for homeowners, 900–1200 words. It has plenty of public sources and concrete numbers to check.
