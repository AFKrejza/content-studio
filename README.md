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

```powershell
python -m studio "How well do heat pumps work in cold climates?" --audience "homeowners" --words 900-1200
```

- **Post:** [examples/heat-pumps-cold-climates.md](examples/heat-pumps-cold-climates.md)
- **Trace:** [outline of every step](examples/heat-pumps-cold-climates-trace.md), LangSmith trace `01a28ff1-88c4-761c-b57d-504504dd1cc4`

The researcher kept 5 sources and 43 verified facts. The run took just under 8 minutes, plus the wait for approval, and cost about $1.94 at list prices:

| Agent | Calls | Input tokens (cached) | Output tokens | Cost |
|---|---|---|---|---|
| Researcher | 7 | 293,326 (167,258) | 7,598 | $0.44 |
| Outliner | 1 | 7,038 (0) | 2,625 | $0.08 |
| Writer | 9 | 263,076 (204,104) | 3,498 | $0.19 |
| Fact-checker, incl. final check | 4 | 115,072 (79,932) | 41,011 | $1.00 |
| Editor | 2 | 18,362 (0) | 7,743 | $0.23 |
| SEO | 1 | 3,273 (0) | 1,180 | under $0.01 |

**What the loops did**

1. The fact-checker found 4 problems in the first draft and sent it back. One was a savings figure of $500 per year, stated as current although the source is from May 2023.
2. The writer revised the three sections concerned, and the second check was clean.
3. The editor then removed the dates the writer had just added. The final check caught this and sent the post back to the editor.
4. The editor restored the date of the savings figure, but only softened the sentence on ENERGY STAR testing.

**Approved with two known problems.** The limit of two editing passes was reached, so both were listed at the approval step, and the human approved the post with them:

- The sentence on ENERGY STAR testing is still marked as outdated, because it does not say that the requirements date from January 2023. The post tells readers to check the current ones.
- The post has 1,211 words, 11 over the limit.

With `--auto`, this post would have been saved as a draft.

## Retrospective

Four full runs were started, all on the same topic. The first stopped when the API credit ran out.

| Run | Result | Words | Time | Cost |
|---|---|---|---|---|
| 1 | Stopped during the second fact-check | – | – | $1.03 |
| 2 | Draft, 2 open problems | 1,398 | 20.5 min | $4.66 |
| 3 | Draft, 1 open problem | 1,169 | 9.5 min | $2.52 |
| 4 | Approved, 2 open problems | 1,211 | 8 min | $1.94 |

**What worked**

- **Checking again after editing.** In run 4 the editor undid two corrections while polishing. Without the final check, nobody would have been told.
- **Letting code check the checker.** The fact-checker has to support its verdict with a quote, and code looks that quote up in the source. In a separate test with three planted false claims it found all three, without false alarms.
- **Building the graph with fake agents first.** Every route and loop limit was tested before the first paid call.

**What did not work at first**

- **Too few facts.** In run 1 a single extraction call for all pages returned one fact, and the writer filled the gaps from general knowledge. There is now one call per source and a minimum number of facts.
- **Supported is not the same as true.** In run 2 an old government page backed a tax credit that had apparently ended. Sources now carry their date, and the fact-checker can mark a claim as outdated.
- **Expensive checking.** The fact-checker caused $3.27 of the $4.66 in run 2. It now runs at medium effort and rechecks only changed sections. In the planted-error test, medium effort missed one subtle overstatement that high effort had found.

**What is still weak**

- The editor's prompt protects numbers and degrees of certainty, but does not mention dates. That is the first thing to change.
- The length limit is checked after editing, so a late correction can push the post over it again.
- The quality of the post depends on what the researcher finds. Run 4 used only 5 sources and cites a news summary of the Oxford study, not the paper itself.
- All improvements were made on one topic. Other topics are untested.

More detail is in [NOTES.md](NOTES.md).

## Project layout

```
studio/    __main__.py (command line) · graph.py (nodes, loops, approval) · agents.py (the six agents)
           llm.py (Claude calls, cost) · checks.py (code checks) · publish.py (Markdown output)
           state.py · schemas.py · config.py (models, limits)
prompts/   one file per agent, plus the researcher's fact extraction
tests/     the real graph with fake agents, the real agents with a mock API
scripts/   smoke.py
examples/  an approved post and the outline of its trace
```
