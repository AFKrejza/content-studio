# Content Studio

A multi-agent pipeline that turns one topic prompt into a fact-checked Markdown blog post with inline citations.

Six Claude agents work on one shared state. The fact-checker sends the draft back to the writer when a claim does not hold up, and a human approves the post before it is published.

## Architecture

```mermaid
flowchart TD
    T([topic + brief]) --> R[Researcher]
    R -->|under 3 usable sources| X([stop])
    R -->|sources + facts| O[Outliner]
    O -->|outline| W[Writer]
    W -->|draft| F[Fact-checker]
    F -->|problems, max 2 revisions| W
    F -->|clean, or limit reached| E[Editor]
    E -->|edited post| C[Final check]
    C -->|problems, max 1 retry| E
    C --> S[SEO agent]
    S --> H{{Human approval}}
    H -->|revise + comment| W
    H -->|approve| P([output/slug.md])
    H -->|reject| D([output/drafts/slug.md])
```

The final check is the fact-checker again, run on the edited text. Without it, the editor could turn "may reduce" into "reduces" after the facts were checked.

### Agents and models

All agents use Claude through the Anthropic API.

| Agent | Model | Effort | Why this model |
|---|---|---|---|
| Researcher | `claude-sonnet-5-5` | medium | Reads the most text; the work is mostly searching and selecting |
| Outliner | `claude-opus-5-5` | medium | One short call that shapes everything after it |
| Writer | `claude-sonnet-5-5` | medium | One call per section. A different model from its checker, so they are less likely to share blind spots |
| Fact-checker | `claude-opus-5-5` | medium | The hardest judgement in the pipeline. High effort cost far more and found only slightly more |
| Editor | `claude-opus-5-5` | medium | Decides the quality of the final prose |
| SEO | `claude-haiku-5-5` | low | Small, well-defined task |

Each can be changed in `.env`, for example `WRITER_MODEL=claude-opus-5-5` or `WRITER_EFFORT=high`. The prompts are in [prompts/](prompts/).

### Why LangGraph

The pipeline needs loops, shared state and a pause for human approval. LangGraph has all three built in, and its checkpoints let a run continue after a restart. Compared with n8n, the whole pipeline is ordinary Python: it can be reviewed in git and tested with fake agents, without calling a model.

### Shared state

Defined in [studio/state.py](studio/state.py):

| Key | Content | Written by |
|---|---|---|
| `corpus`, `facts` | Text of every fetched page; key facts with a quote from their source | Researcher |
| `outline` | Sections with goal, target length, key claims and their sources | Outliner |
| `draft` | Sections with `[S1]` citation markers | Writer |
| `open_problems`, `review_notes` | What must be fixed now; full history of everything flagged | Fact-checker, final check, human |
| `edited`, `seo`, `final_post` | Edited sections, metadata, published Markdown | Editor, SEO agent, publish step |

### Models judge, code verifies

The fact-checker is a model too, so code checks its work ([studio/checks.py](studio/checks.py)):

- For every supported claim it must quote each cited source, and the quote must really appear in that source.
- Every sentence with a citation must have been checked.
- Every citation must point to a source the researcher fetched.
- If a claim only lacks its citation and the fact-checker proved it with a real quote, code adds the marker, without another round.

Code also enforces the length of the post and the SEO limits, and drops researched facts with an inexact quote. Anything that fails goes back to the responsible agent.

Sources carry their publication date, so claims about prices, laws or subsidies from old pages are flagged as outdated. Commercial sources are dropped when at least four independent ones were found. After a revision, only the changed sections are checked again.

Search results are not used as evidence, because the API returns their content encrypted. Only pages the researcher fetched count.

### When problems remain

The loops are limited, so a run always ends. If problems are left, they are listed at the approval step and the human decides. With `--auto` there is no human, so such a post is saved as a draft and never published.

## Setup

Requires Python 3.11 or later (tested on 3.14, Windows).

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env         # then fill in the keys
python -m pytest -q            # no keys needed
python scripts\smoke.py        # one small real call to check the keys
```

For traces, set `LANGSMITH_TRACING=true`, `LANGSMITH_API_KEY` and the endpoint of your LangSmith region in `.env`. The other LangSmith settings say which agent or project receives the traces. Traces contain the complete prompts and fetched pages.

## Usage

```powershell
python -m studio "How well do heat pumps work in cold climates?" --audience "homeowners" --words 900-1200
```

| Flag | Meaning |
|---|---|
| `--audience`, `--tone`, `--words MIN-MAX` | The brief (default: general readers, friendly and factual, 900-1200) |
| `--auto` | No approval step: publish only if every check passes |
| `--resume RUN_ID` | Approve a waiting run later, or continue one that failed |
| `--seed-error` | Demonstration: puts a false claim into the first draft, to show the revision loop |

At the approval step you can approve, reject, ask for changes with a comment (twice at most) or decide later. Every run ends with a table of tokens and estimated cost per agent.

## Observability

Each session is one LangSmith trace named `content-studio`. It contains every graph node, with the Claude calls nested inside: prompts, answers, thinking summaries and token usage. A run that is resumed later adds a second trace with the same `thread_id`.

## Example run

*To be added after the first full run: post, trace link, screenshots and measured cost.*

## Retrospective

*To be added after the full runs. Notes are collected in [NOTES.md](NOTES.md).*

## Project layout

```
studio/    __main__.py (command line) · graph.py (nodes, loops, approval) · agents.py (the six agents)
           llm.py (Claude calls, cost) · checks.py (code checks) · publish.py (Markdown output)
           state.py · schemas.py · config.py (models, limits)
prompts/   one file per agent, plus the researcher's fact extraction
tests/     the real graph with fake agents, the real agents with a mock API
scripts/   smoke.py
```
