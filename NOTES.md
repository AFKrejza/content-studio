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

**Run 2, heat pumps (2026-12-19).** Finished as a draft: $4.66, 20.5 minutes. 8 sources, 66 verified facts, 6 sections.

- The loop worked: 15 problems in the first draft (13 missing citations, 2 overstated claims), 1 after each revision.
- Still open at the end: 1,398 words instead of 900-1200, and one overstated claim.
- **An outdated claim passed.** A 2023 energy.gov page still advertises a US tax credit that, to our knowledge, has ended. Checking against sources cannot show that a source is out of date. Sources now carry their publication date, and the fact-checker has an `outdated` verdict. Modified dates are no use: energy.gov renews them on old articles.
- **Weak sources.** An anonymous guide site was cited most. The researcher now labels sources as independent or commercial, and commercial ones are dropped when 4 independent ones remain.
- **Length.** The writer was 50% over its targets from the start. The outline now has fewer claims, and an overlong section is shortened at once.
- **Cost.** The fact-checker caused $3.27: it read the whole post five times and wrote up to 31,300 tokens, close to the limit of 32,000. Now only changed sections are checked again, at medium instead of high effort.

**Planted errors.** Three false claims were put into the post of run 2, next to the outdated tax credit. At medium effort the fact-checker found all four, without false alarms, for $0.67. It missed a subtle overstatement that high effort had found ("even then the units beat electric resistance heat").

**Run 3, heat pumps (2026-12-19).** Finished as a draft: $2.52, 9.5 minutes, 1,169 words. 7 independent sources, 42 verified facts. Trace 01a28fe1-5736-7788-a84a-0f3faf4e8fa5.

- The changes after run 2 worked: the length fits, no commercial sources, no tax credit, and about half the cost and time.
- The loop ran twice: 8 problems, then 4, then 1. Real catches: "commercially available models" when the source compared only two units, and a 2023 savings figure presented as current.
- The only open problem was a missing citation on the opening sentence. The fact-checker found such sentences in every round, also in text it had passed before, and it already knew the source. Code now adds these markers itself when the quote is verified.
- The stricter source rule has a price: the post relies on few studies and reads drier than run 2.

**Run 4, heat pumps (2026-12-19).** Approved by a human and published: about $1.94, just under 8 minutes plus 58 minutes waiting for approval, 1,211 words. 5 independent sources, 43 verified facts. Trace 01a28ff1-88c4-761c-b57d-504504dd1cc4.

- Fact-check: 4 problems, then none. Final check: 2, then 2.
- **The editor undid corrections.** The writer had added "May 2023" to the savings figure and "effective January 1, 2023" to the ENERGY STAR requirements. The editor removed both, and the final check flagged both. The editor prompt protects numbers, names and certainty, but does not mention dates.
- Open when approved: the ENERGY STAR sentence (no date, only a hint to check the current requirements) and 11 words too many.
- First real use of the approval step. The run and the approval are in one trace.

**Run 5, heat pumps (2026-12-19).** Revised once by a human, then approved and published: about $3.80 ($2.47 up to the first approval step, $1.34 for the revision), 16 minutes of work, 1,142 words. 6 independent sources, 51 verified facts. Same code as run 4. Trace 01a29031-009b-748d-a151-798f0538bba1.

- Before the revision: fact-check 2, 4, 0 problems; final check 3, then 1 (1,206 words). After it: fact-check 2, 0; final check 1, 1.
- **The editor undid corrections again**, before and after the revision. Both times it removed "as of April 2024". It also wrote "another analysis" again after the writer had removed it, and its first pass took the post from 1,168 to 1,294 words.
- The last open problem (a definition of COP without a source) was added by the editor in its final pass, when no retry was left.
- The comment asked for a shorter section on field tests. The writer cut it from 221 to 206 words, the editor brought it to 224. The limit was met because other sections got shorter.
- The meta description overstates the source on backup heat. Nothing checks the SEO text.
- Found afterwards: the energy.gov source is offline. `web_fetch` returned a cached copy dated 2024-04-25. An archived copy from 2024-05-03 contains all seven quotes used from it. Nothing in the pipeline tests whether a source is still online.
