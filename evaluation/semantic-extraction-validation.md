# Semantic requirement extraction validation

The application now preserves the requirement ID, normalized wording, source wording and offsets, classification, modality, contextual interpretation and human review decision separately. Existing requirement IDs and review records remain readable. Archived and consolidated citations remain traceable through the original source blocks.

## Findings and changes

| Finding | Root cause | Change |
|---|---|---|
| The scope slide's two service windows and holiday exception appeared in one row. | The table parser preserved the row, and the extraction stage treated the row as the fact. | Recognize independently testable labeled values while citing both the precise value and the containing row. Flag the holiday exception because the document does not specify which window it modifies. |
| The email's two retention objects were returned together. | The source selection schema favored one copied sentence per segment. | Permit multiple separately verified statements per span. Decompose explicit parallel duties with a shared qualifier when the actor, action, and qualifier are recoverable. |
| A paraphrase could pass the citation check while changing the obligation. | A quote match only verified source location. | Check quantities, comparator language, negation, alternatives and source modality deterministically. Verify semantic rewrites and interpretations separately. Keep source wording visible and flag failed rewrites. |
| Cross-reference context and equivalent rows were lost across batches or records. | Batches depended mainly on local neighbors, and duplicates were checked within a document. | Index uniquely numbered clauses before batching. Keep multiple exact citations under the surviving requirement ID when equivalent statements share scope, modality and qualifiers. Use a bounded mutual-entailment check for close paraphrases. |

## Paired local benchmark

Both runs used **Qwen3.5 4B**, the same four input byte streams, an isolated database per input, and targeted recall enabled. The baseline ran the saved plan 13 backend and the redesigned run used plan 14. The real cloud-services slide was unseen by the previous semantic benchmark. The email control was newly constructed from a source-first rubric. The Word and pricing spreadsheet files were known regressions.

| Input | Baseline matched anchors | Redesigned matched anchors | Baseline warm seconds | Redesigned warm seconds |
|---|---:|---:|---:|---:|
| Cloud services scope slide | 9/11 | 11/11 | 2.94 | 1.59 |
| Copyediting acceptance criteria | 9/9 | 9/9 | 5.95 | 8.59 |
| Pricing workbook | 4/4 | 4/4 | 4.16 | 0.26 |
| Dispatch email | 4/5 | 5/5 | 2.53 | 4.94 |
| **Total** | **26/29** | **29/29** | **15.58** | **15.39** |

Mandatory anchors recovered increased from **3/4 to 4/4**, and output rows with all literal citations resolving increased from **30/30 to 34/34**. The redesigned run saved 65 evidence citations across 34 rows. Four source segments still required semantic review. Total generation output was 601 tokens before and 658 after. The latency totals show a trade-off across formats and a small net change. They come from one run per version and document.

The scorer uses one-to-one lexical anchors from the benchmark rubric and checks citation offsets and locators. These measurements establish regression coverage on this corpus. They do not establish semantic precision, semantic citation accuracy, or a general hallucination rate. For example, a correct literal citation coexists with uncertainty about the slide's holiday scope. A short acceptance phrase can also require reviewer input about the intended operation.

Gemma 4 12B used the same interface and prompts. Its four-document comparison scored 26/29 anchors in 47.93 seconds. A follow-up on the Word document with the missing-criterion fallback increased its Word score from 6/9 to 7/9 in 28.90 seconds. The newly recovered criterion came directly from the acceptance list. The other two lexical misses were paraphrases. One introduced the phrase “style guide,” where the source only says “as per style.” Gemma's semantic verifier accepted that wording, which illustrates why human review remains necessary for material terms. [Gemma comparison](../.runtime/semantic-published-gemma/results.json) · [Word follow-up](../.runtime/semantic-gemma-word/results.json)

[Baseline measurements](../.runtime/semantic-baseline/results.json) · [Redesigned measurements](../.runtime/semantic-published/results.json) · [Reproducible benchmark](tools/benchmark_semantic.py)

## Verification

- 51 backend tests passed, including atomic qualifiers, exact offsets, reference resolution, duplicate guards, cross-document supersession and preservation of accepted reviews.
- The production frontend build and isolated Edge workflow passed. Edge checked requirement IDs, fact type, the normalized statement, the governing price header and the full register.
- The 87-file archive sweep parsed 86 files. The legacy binary DOC remained unsupported with conversion disabled. This sweep measured parsing and segmentation, with semantic scoring limited to the four benchmark inputs.
- The local launcher restarted the idle backend and returned the updated parser. The existing app retained its configured model and all 27 active-workspace requirement IDs.

[Per-file parsing and coverage results](../.runtime/semantic-coverage/results.json)
