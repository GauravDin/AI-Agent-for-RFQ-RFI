# Local requirement extraction audit

2 December 2026 · NVIDIA GeForce RTX 5060 Laptop GPU · 8,151 MiB dedicated memory

**Decision.** Gemma 4 12B recovered more of the procurement details tested, at nearly four times the warm document-processing time of Qwen 3.5 4B. Neither meets the completeness target on the new source-based review. The highest-value engineering changes are preserving governing list and table context, recovering omitted facts, and verifying classification. This audit used isolated test databases and read the application database in a single read-only transaction. The application remains configured for Gemma.

## What was evaluated

- **Application outputs.** All 194 saved requirements from eight extraction runs in four workspaces. The active workspace holds 24. Three workspaces in Trash hold the other 170. Five document records represent two distinct PDF byte streams. Original model classifications for two subsequently accepted items were recovered from the review audit trail.
- **Document workflow.** Upload and archive expansion create immutable original blobs and versioned source blocks. Extraction segments and batches the blocks, selects source spans, persists the first pass, runs targeted recall and verifies selected rows. The review UI exposes evidence, unresolved segments and run state. Requirements feed issue analysis, compliance review and drafting. Draft quality is outside the extraction metrics.
- **Live comparison.** Five real archive members and one new email control, six identical byte streams per model, fixed order, one run per model and document. The two models ran sequentially with a fresh database for each document, 4,096-token context, 1,280-token output ceiling and second pass enabled. Each model started unloaded. Warm document time includes parsing, OCR where applicable, inference, retries, persistence and benchmark overhead. The archive and raw measurements remain local.
- **Accuracy evidence.** The source-first rubric covers 19 actionable facts across a Word acceptance list, Excel pricing form and synthetic email. The two Office files were absent from the earlier semantic benchmark reports inspected. The other three files are regression probes. Both project annotation packets inspected are unreviewed and contain zero annotations. There is no independently adjudicated industry-wide accuracy estimate. [Scoring rubric](extraction-audit-rubric.md)

## Full archive parsing and source coverage

I re-ran the current native parsers, OCR, table extraction, segmentation and recall routing on **all 87 archive members** in 157.31 s. All 87 SHA-256 hashes and all per-file block counts matched the earlier sweep. The parser produced blocks for 52/52 PDFs, 19/19 DOCX, 11/11 XLSX, 3/3 PPTX and 1/1 XLSM. Legacy conversion was disabled for the remaining binary DOC. Across the 86 readable files there were **26,895 blocks and 36,158 segments**. Forty-one files had parser warnings. Of these, 22 contained a combined 574 low-confidence OCR blocks. There were 128 raster/diagram warnings, 17 OCR-no-text warnings and 12 merged-cell warnings. A file counted as parsed when it yielded source blocks, even if an individual page or region needed review.

Of 36,158 segments, **3,781 were ineligible for primary extraction** as headings, fragments, examples or table context. Sixty-four of those contained a strong obligation marker, spread across 19 files. Twelve excluded table cells in three files contained a screened action signal. The three files were a PowerPoint stakeholder matrix, a Word SOW and a prebid-response PDF. These are counts of exposures requiring adjudication. A heading can legitimately contain “required.” In the PowerPoint benchmark, the original cells and both sets of predictions confirm actual omissions. If every segment had been omitted on the first pass, the application's routing rules would have selected 19,722 segments for recall and 4,621 for unresolved-obligation review. Those are eligibility counts, not observed false negatives. Full model inference was restricted to the six paired inputs. [Per-file corpus audit](../.runtime/extraction-audit-dec02/corpus-audit.json)

## Saved outputs and evidence verification

Every one of **195/195 citations** pointed to the correct document, source block, locator and extraction method. For 96 citations, stored offsets also resolved to the quote. For the 99 older or otherwise offset-free citations, normalized containment was checked. Every saved statement was present in its primary quote after normalization. Of 194 items, 193 carried the application status `source_exact` and one carried `semantic_review_required`. An exact quote can still have the wrong actor, type, force or purpose. These checks provide no general semantic hallucination rate.

The table shows saved runs for models available in the current app.

| Saved run | Plan | Rows | Matched diagnostic anchors | Observed outcome |
|---|---:|---:|---:|---|
| Qwen3.5 4B, conversational PDF | 6 | 28 | 11/12 | Missed the clarification mitigation |
| Gemma 4 12B, conversational PDF | 12 | 24 | 11/12 | Partial in 91.75 s, malformed quotation rejected twice |

The latest saved Gemma run accounted for 45/45 segments but omitted the text-query scope item and both explicitly labeled risks. The current run includes verbatim product attribute and filter lists as standalone requirements. On the rendered source page both lists qualify the preceding recommendation capability. One older document record has 23 duplicate candidates among 57 active rows across its two successful runs. They account for 23/194 (11.9%) of the historical inventory and 0/24 of the active workspace under this detector. This is a within-document measure. Repeated files across workspaces were excluded. Two reviewed objectives now marked mandatory were originally `unknown`; assigning those edits to the models would distort the result. [Record-by-record checks](../.runtime/extraction-audit-dec02/saved-record-audit.json)

## Paired local model benchmark

| Real input or control | Gemma anchors | Qwen anchors | Gemma seconds | Qwen seconds |
|---|---:|---:|---:|---:|
| Conversational shopping PDF | 11/12 | 12/12 | 65.41 | 16.39 |
| Charger installation PPTX | 2/2 | 2/2 | 56.71 | 11.27 |
| Copyediting acceptance criteria DOCX | 6/9 | 6/9 | 15.63 | 4.24 |
| Revised bill of materials XLSX | 4/4 | 0/4 | 10.97 | 4.54 |
| Seven-page scanned dealer RFQ | 4/4 | 3/4 | 98.38 | 26.37 |
| Calibration policy EML | 4/4 | 4/4 | 11.04 | 2.55 |
| **Total** | **31/35** | **27/35** | **258.14** | **65.38** |

These anchors check selected words in eligible fact types. The spreadsheet illustrates why that score needs a separate semantic review. Gemma hit every lexical anchor but omitted the governing total-cost or unit-price evidence from three rows. Qwen copied all four source items and classified all four as objectives. The scan contains a March 2025 go-live condition covering 65 dealers. Gemma recovered that anchor and Qwen missed it in this run. Both missed the independent customer-feedback action in the slide even though both hit the two predefined slide anchors.

| Runtime and fidelity | Gemma 4 12B | Qwen3.5 4B |
|---|---:|---:|
| Cold model warm-up, seconds | 13.63 | 5.11 |
| Median time to first visible token per generation call, seconds | 0.73 | 0.20 |
| Output tokens/s, pooled evaluation count and duration | 32.5 | 71.8 |
| Sampled peak device memory, MiB | 6,700 | 3,770 |
| Complete / partial documents | 3 / 3 | 4 / 2 |
| Accounted segments | 197/197 | 197/197 |
| Rows with all citations exact | 99/99 | 108/108 |
| Primary-quote numeric matches among numeric candidates | 15/15 | 18/18 |
| Primary-quote numeric and condition-marker matches among eligible rows | 22/22 | 24/24 |

There were 36 Gemma and 38 Qwen generation calls. No live HTTP timeout reproduced. Gemma produced out-of-range verifier row IDs in four batches across three documents. First-pass rows survived. Qwen had zero failed batches and nine rejected selections across the XLSX and scan. Each model had one repeated normalized statement in the slide. The source has the same alert text in two stakeholder rows. Keeping the recipients distinct is correct, and the outputs need stronger recipient evidence.

Device memory is sampled with `nvidia-smi` and includes other device allocations. Ollama's resident-model endpoint reported equal total and VRAM allocations for both models, approximately 0.87 GiB for Gemma and 2.92 GiB for Qwen. Gemma's allocation counter is too small to establish full weight residency. Placement by layer was unverified because automatic approval review for the optional runner-log inspection hit its usage limit. Cold timing measures model warm-up with an unloaded runner and potentially warm filesystem cache. There are no repeated trials or production tail-latency estimates. [Gemma measurements](../.runtime/extraction-audit-dec02/gemma4-12b.json) · [Qwen measurements](../.runtime/extraction-audit-dec02/qwen3.5-4b.json) · [Source hashes](../.runtime/extraction-audit-dec02/manifest.json)

## Source-based semantic scoring and acceptance gates

The score below requires an actionable output to support the operation and all material conditions with its own citations. Precision measures predicted actionable rows. Misclassifying valid actions as objectives loses recall and can inflate precision. Optionality and fine-grained type accuracy are assessed separately. The observed semantic scores are provisional analyst judgments.

| Document | Expected actionable facts | Gemma matched / predicted actionable | Qwen matched / predicted actionable |
|---|---:|---:|---:|
| Copyediting DOCX | 11 | 7/8 | 7/7 |
| Pricing XLSX | 4 | 1/4 | 0/0 |
| Calibration EML | 4 | 4/4 | 4/4 |
| **Total** | **19** | **12/16** | **11/11** |

For both models, DOCX facts 1–7 in the rubric matched. Neither preserved “sentence case” with all three governed targets. Gemma omitted facts 9–11. Qwen emitted those facts as objectives. Only Gemma's XLSX row 11 had sufficient price-basis evidence. In the email, both preserved all four substantive meanings, both omitted the stated search-time objective, and both assigned `unknown` to the explicitly discretionary “may request” row. Both preserved the waiver, prohibition, timing, and absence of a translation obligation. Against the two negative controls per model, neither the stated goal nor the historical four-minute inspection became an invented obligation. The pricing form and the five slide headings illustrate semantic false positives despite literal source support.

| Gate | Gemma | Qwen | Interpretation |
|---|---:|---:|---|
| Precision ≥95% | 75.0% | 100.0% | Observed on 16 and 11 actionable predictions. Population gate unverified |
| Recall ≥95% | 63.2% | 57.9% | Both miss the target on these 19 facts |
| F1 | 68.6% | 73.3% | Micro-average across the three files |
| Mandatory recall ≥98% | 2/2 | 2/2 | Two explicit mandatory examples are insufficient for acceptance |
| Citation correctness ≥99% | 99/99 literal | 108/108 literal | Literal check passed on the six documents. Semantic citation gate unverified |

Earlier Qwen regression outputs matched 57/57 provisional anchors, including 11/11 mandatory. The archived addendum, contract, scan, Word and email probe matched 18/19, including 7/8 mandatory. Inspecting the apparent statutory-records miss exposed a scorer defect. The model returned a records obligation and a separate timely-returns obligation, both mandatory. The benchmark expected both phrases in one row. Other contractual errors are genuine. For example, warranty language about obtaining permits appeared as an objective. These results do not support a generic ≥95% accuracy claim.

## Priorities and proposed fixes

| Priority | Observed failure and root cause | Proposed change and acceptance check |
|---|---|---|
| P0 | **Actions disappear before recall.** The Word parser keeps title styles but drops list relationships. The acceptance lead-in becomes a fragment. Skipped items for template queries, reference styling and journal titles qualify for neither recall nor human escalation. In PowerPoint, neighboring cells without recognized wording become `table_context`; these include customer feedback, dispatch and a conditional late-delivery alert. | Carry list identity, hierarchy and governing text across batches. Build each candidate from its cell plus row and column headers. Limit automatic context-only decisions to positively identified labels. Require an extract, a documented exclusion or an unresolved review item for each plausible action. Recheck the omitted Word facts and all stakeholder-stage cells. [Parser](../backend/parsers.py) · [Segmentation and recall](../backend/extraction.py) |
| P0 | **Exact citations can support the wrong claim.** Neither model linked the pricing basis to the first three price entries. Qwen turned the price form into objectives and five slide column headings into scope. The verifier runs only for three flags, so ordinary literal selections can bypass classification review. | Preserve blank response columns, merged headers, inherited units, actors and effective scope. Cite the governing header and the value cell together. Validate action, actor, type, modality and conditions separately. Escalate unverifiable fields. Score with header-dependent prices, source roles, discretionary rights and scoped examples. |
| P1 | **Valid facts are lost to quote and verifier formatting.** Gemma changed `(text-based).` to `(text-based.)` on both passes. Its verifier returned invalid indexes in four live batches. Repeating the same selection wastes time and can preserve the same omission. | Emit row or span IDs with server-resolved quotes. Constrain verdicts to the IDs in the current request. On a rejected quote, retry once against just the original candidate and its governing context. Persist reviewable first-pass results and surface the unresolved source. Validate punctuation, altered numbers and cross-row conditions independently. |
| P1 | **Historical reruns create duplicate review work.** A reparse assigns new block IDs and a new run configuration. Earlier requirements remain active and the read path can only flag historical duplicates. Identical wording can also belong to different stakeholders. | Reconcile source revisions using original digest, stable spans, governing actor and qualifiers. Preserve reviewed decisions and history. Expose replacements, changed facts and conflicting classifications for confirmation. Test both the 23 historical candidates and the separate stakeholder alerts. |
| P1 | **Evaluation rewards lexical matches and conflates split facts with omissions.** Benchmarks omit material label classes from their denominator and can credit a copied phrase without its header. The contracts example shows the opposite error. | Commission independent source-first annotation by document family and industry, with adjudication of disagreements. Label atomic facts, approved many-to-one equivalences, actor, modality, governing evidence and negative examples. Freeze untouched document families before tuning. Report per-format recall, type confusion, unsupported claims, citation entailment and clustered uncertainty intervals. |
| P2 | **OCR and latency need explicit escalation criteria.** The scanned RFQ contained a visible capability matrix. Visual triage can identify regions for review but cannot supply independently cited requirements. Automatic visual targeting prioritizes low-confidence OCR and can leave diagram-only warnings uninspected. Normal run telemetry omits verifier calls from its stage metrics. | Preserve bounding boxes and matrix associations. Queue high-risk unverified regions even with legible OCR. Record verifier latency, retries, input/output tokens and effective memory placement per stage. Benchmark Qwen first with Gemma on unresolved spans, including both model load times and queue time. Require coverage at least equal to the better single-model result before enabling routing. [Visual targeting](../backend/visual_review.py) · [Extraction jobs](../backend/extraction_jobs.py) |

**Model choice.** Keep Gemma as the review-oriented option for commercial tables and scanned schedules. Qwen3.5 4B is the better measured latency baseline on this GPU. The observed advantage reverses by document. The proposed two-stage route has not been benchmarked.

## Reproduction

From the repository root, run the following in PowerShell with the project virtual environment, an idle local Ollama service and the two installed models. Use a fresh output directory. The scripts require no cloud service or API credential.

```powershell
$env:TESSERACT_CMD = 'C:\Program Files\Tesseract-OCR\tesseract.exe'
$archive = Join-Path $env:USERPROFILE 'Downloads/RFQ-RFI-SampleData.zip'
$out = '.runtime/extraction-audit-repeat'
backend/.venv/Scripts/python.exe evaluation/tools/audit_local_extraction.py $archive $out
backend/.venv/Scripts/python.exe evaluation/tools/audit_saved_extraction.py backend/data/pilot.sqlite3 $archive .runtime/universal/parse-final.json "$out/saved-record-audit.json"
backend/.venv/Scripts/python.exe evaluation/tools/audit_source_coverage.py $archive "$out/corpus-audit.json"
```

The existing extraction regression suite also passed, 19/19. Those tests cover implementation behavior. The independent semantic acceptance gates remain open.
