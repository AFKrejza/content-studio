# Content Studio

A multi-agent pipeline that turns one topic prompt into a fact-checked Markdown blog post with inline citations.

Six Claude agents work on one shared state. The fact-checker sends the draft back to the writer when a claim does not hold up, and a human approves the post before it is published.

## Architecture

```mermaid
flowchart TD
    T([topic + brief]) --> R[Researcher]
    R -->|too few sources or facts| X([stop])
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

You do not need to run anything to see a result: there is a complete [example run](#example-run) with post and trace. The tests run without any keys. Only new posts need an Anthropic API key with credit.

Requires Python 3.12 or later (tested with 3.12 and 3.14 on Windows and 3.12 on Ubuntu). Run everything from the root of this repository.

**1. Install**

Windows (PowerShell):

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
```

If PowerShell refuses to run the activation script, run `Set-ExecutionPolicy -Scope Process RemoteSigned` first. It only applies to the current window.

macOS or Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

**2. Run the tests** (no keys, no cost)

```
python -m pytest -q
```

**3. Add the key.** Open `.env` and fill in `ANTHROPIC_API_KEY`. Then check it with one small call, which costs well under a cent:

```
python scripts/smoke.py
```

**4. Tracing (optional).** Set `LANGSMITH_TRACING=true`, `LANGSMITH_API_KEY` and the endpoint of your LangSmith region in `.env`, then run the smoke test again. It reports whether LangSmith accepted the trace. Traces contain the complete prompts and fetched pages.

## Usage

```
python -m studio "How well do heat pumps work in cold climates?" --audience "homeowners" --words 900-1200
```

The full runs so far cost $2 to $5 and took 8 to 20 minutes. Progress is printed after every step. At the end, the program shows the path of a preview file and asks for approval: `a` approves, `r` asks for a change, `d` rejects, `q` decides later. Approved posts are saved in `output/`, rejected ones in `output/drafts/`.

| Flag | Meaning |
|---|---|
| `--audience`, `--tone`, `--words MIN-MAX` | The brief (default: general readers, friendly and factual, 900-1200) |
| `--auto` | No approval step: publish only if every check passes |
| `--resume RUN_ID` | Approve a waiting run later, or continue one that failed |
| `--seed-error` | Demonstration: puts a false claim into the first draft, to show the revision loop |

Changes can be requested twice per run; each round costs about $1 to $1.50. If a run stops, for example because of a missing key, it prints the `--resume` command that continues it. Every run ends with a table of tokens and estimated cost per agent.

## Observability

Each session is one LangSmith trace named `content-studio`. It contains every graph node, with the Claude calls nested inside: prompts, answers, thinking summaries and token usage. A run that is resumed later adds a second trace with the same `thread_id`.

## Example run

```powershell
python -m studio "How well do heat pumps work in cold climates?" --audience "homeowners" --words 900-1200
```

- **Post:** [examples/how-well-heat-pumps-work-cold-climates.md](examples/how-well-heat-pumps-work-cold-climates.md)
- **Trace:** [public LangSmith trace](https://aws.smith.langchain.com/public/123c74e1-4943-439e-b331-26fa6c17faac/r) with all prompts and answers, or the [outline of every step](examples/how-well-heat-pumps-work-cold-climates-trace.md)

The researcher kept 6 sources and 51 verified facts. The human asked for one revision and then approved the post, which has 1,142 words. The agents worked for 16 minutes and cost about $3.80 at list prices. The revision accounts for 6 minutes and $1.34 of that.

| Agent | Calls | Input tokens (cached) | Output tokens | Cost |
|---|---|---|---|---|
| Researcher | 7 | 292,191 (168,273) | 8,417 | $0.44 |
| Outliner | 2 | 16,788 (0) | 3,286 | $0.13 |
| Writer | 18 | 692,468 (549,648) | 9,060 | $0.47 |
| Fact-checker, incl. final check | 9 | 338,054 (283,872) | 98,663 | $2.28 |
| Editor | 4 | 41,947 (0) | 15,669 | $0.48 |
| SEO | 3 | 9,968 (0) | 2,170 | under $0.01 |

**What the loops did**

| Step | Problems found | What happened |
|---|---|---|
| Fact-check, first draft | 2 | Back to the writer. The draft presented two reports on the same Oxford study as two separate analyses |
| Fact-check, revision 1 | 4 | Back to the writer |
| Fact-check, revision 2 | 0 | On to the editor |
| Final check | 3 | Back to the editor, which had brought back the "another analysis" mistake and made the post 126 words longer |
| Final check, second pass | 1 | 1,206 words, 6 over the limit |
| **Human** | – | **Revise:** shorten the section on field tests to get the post under 1,200 words |
| Fact-check | 2 | Back to the writer. One claim left out that it only applies to very cold regions |
| Fact-check, revision 1 | 0 | On to the editor |
| Final check | 1 | Back to the editor, which had removed the date "as of April 2024" |
| Final check, second pass | 1 | The date is back, but the editor added a definition without a source |
| **Human** | – | **Approve** |

Start of the trace, with the fact-checker sending the draft back to the writer twice:

![LangSmith waterfall from the researcher to the third fact-check](examples/trace-1.png)

End of the trace, from the requested revision to publishing. The human's comment is on the right, under `decision`:

![LangSmith waterfall from the human revision to the publish step](examples/trace-2.png)

**Approved with one known problem.** The post explains the efficiency measure COP as "how many units of heat you get for each unit of electricity". The explanation is correct, but none of the sources contains it, so it was still flagged when the human approved the post.

**One source is no longer online.** Source 3, the energy.gov page, returns "Page not found". The API's fetch tool served a cached copy from April 2024, which is why the post shows that date. All seven quotes used from it appear in this [archived copy from May 2024](https://web.archive.org/web/20240503161128/https://www.energy.gov/energysaver/air-source-heat-pumps). The post is shown as it was approved, with the original link.

## Retrospective

Five full runs were started, all on the same topic. The first stopped when the API credit ran out.

| Run | Result | Words | Working time | Cost |
|---|---|---|---|---|
| 1 | Stopped during the second fact-check | – | – | $1.03 |
| 2 | Draft, 2 open problems | 1,398 | 20.5 min | $4.66 |
| 3 | Draft, 1 open problem | 1,169 | 9.5 min | $2.52 |
| 4 | Approved, 2 open problems | 1,211 | 8 min | $1.94 |
| 5 | Revised once, then approved, 1 open problem | 1,142 | 16 min | $3.80 |

**What worked**

- **Checking again after editing.** In runs 4 and 5 the editor undid corrections while polishing, mostly dates the writer had just added. Without the final check, nobody would have been told.
- **Letting code check the checker.** The fact-checker has to support its verdict with a quote, and code looks that quote up in the source. In a separate test with three planted false claims it found all three, without false alarms.
- **Building the graph with fake agents first.** Every route and loop limit was tested before the first paid call.

**What did not work at first**

- **Too few facts.** In run 1 a single extraction call for all pages returned one fact, and the writer filled the gaps from general knowledge. There is now one call per source and a minimum number of facts.
- **Supported is not the same as true.** In run 2 an old government page backed a tax credit that had apparently ended. Sources now carry their date, and the fact-checker can mark a claim as outdated.
- **Expensive checking.** The fact-checker caused $3.27 of the $4.66 in run 2. It now runs at medium effort and rechecks only changed sections. It is still the largest cost, and in the planted-error test medium effort missed one subtle overstatement that high effort had found.

**What is still weak**

- **The editor changes too much.** It rewrites the whole post, so it can undo corrections or add new problems, even in its last pass. Its prompt should protect dates, and it should only touch the sections with problems on the second pass.
- **Human comments are not targeted.** A comment goes to every section. In run 5 the human wanted one section shortened. The post did get under the limit, but that section ended up at 224 words instead of 221, and the others were rewritten too.
- **Independent sources can share one origin.** In run 5, two of the six sources report on the same Oxford study. The fact-checker noticed, but the researcher counts them as two.
- **The SEO description is not fact-checked.** In run 5 it says backup heat is "usually needed only below about -10°C", while the source only says that it may be necessary there.
- **Source links are not tested.** The pipeline checks quotes against the fetched text, which can be an old cached copy. It should test each link and treat an old copy as a warning sign.
- All improvements were made on one topic. Other topics are untested.

More detail is in [NOTES.md](NOTES.md).

## Project layout

```
studio/    __main__.py (command line) · graph.py (nodes, loops, approval) · agents.py (the six agents)
           llm.py (Claude calls, cost) · checks.py (code checks) · publish.py (Markdown output)
           state.py · schemas.py · config.py (models, limits)
prompts/   one file per agent, plus the researcher's fact extraction
tests/     the real graph with fake agents, the real agents with a mock API
scripts/   smoke.py (checks the keys)
examples/  an approved post, with the outline and screenshots of its trace
```
