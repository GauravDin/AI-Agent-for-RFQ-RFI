# RFP/RFQ Phase 1 — backend starter

**Status: local inbound pilot.** Based on the Motherson Phase 1 approach note (inbound) and the wider requirements document. The repository root contains the Windows launcher and React frontend. No original customer files are bundled.

## Run the backend separately (Windows PowerShell)

Install Python 3.12 through uv, Ollama, and Tesseract OCR separately. Install the English Tesseract language data (and other needed languages). If Tesseract is not on PATH set `TESSERACT_CMD`. Install LibreOffice only if legacy DOC/PPT input is necessary. Process legacy inputs only in a trusted or isolated environment; the converter is not a hardened sandbox. Review PyMuPDF AGPL/commercial licensing before commercial deployment.

```powershell
uv python install 3.12
uv sync --python 3.12
ollama pull qwen3.5:4b
ollama pull qwen3-embedding:4b
# Start Ollama if not already running: ollama serve
$env:RFP_API_TOKEN = (New-Guid).Guid + (New-Guid).Guid
$env:RFP_DATA_DIR = "data"
# Optional if Tesseract isn't on PATH:
# $env:TESSERACT_CMD = "C:\Program Files\Tesseract-OCR\tesseract.exe"
# Optional only for trusted/isolated legacy conversion:
# $env:ENABLE_LEGACY_CONVERSION = "1"
# $env:SOFFICE_PATH = "C:\Program Files\LibreOffice\program\soffice.exe"
uv run uvicorn main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/docs and enter the token in **Authorize**. Direct HTTP clients use `Authorization: Bearer <token>` for workspace routes. The standalone backend prints a generated token if the environment variable is omitted. The Windows launcher passes its own token to the backend and to the server-side proxy. Keep the pilot on loopback and run a single Uvicorn worker. Configure `RFP_LLM`, `RFP_EMBED`, `OCR_LANG` (for example `eng+hin` if installed), `RFP_PDF_FONT` (optional Unicode TTF) and the loopback `OLLAMA_URL` through environment variables.

## Files

- `parsers.py` — native parsing, OCR, ZIP limits, source locations and explicit warnings.
- `ai.py` — streaming Ollama client, structured output validation, BM25 + vector retrieval, and evidence-backed drafts.
- `extraction.py`, `extraction_jobs.py` — source segments, targeted recall, evidence checks, and persisted batch checkpoints.
- `model_config.py` — local model catalog, download and warm-up state, and persisted selection.
- `claude.py` — Anthropic model access, structured streaming, and Windows encryption for saved API keys.
- `store.py` — workspace-scoped SQLite, original hashes, JSON records and audit log.
- `main.py` — FastAPI API, intake, review, workflows, exports, validation. No binding release endpoint.
- `pyproject.toml` — dependencies; `uv sync` resolves a lockfile locally. Python 3.12 is recommended; 3.14 is not tested.
- `tests/` — real parser and API tests, extraction regressions, and model-provider tests.
- `openapi.json` — API schema snapshot. The offline archive sweep and exact-evidence scoring tools are in `../evaluation/tools/`. The recorded sample metadata is in `../evaluation/reports/sample_report.json`.

## Frontend integration

The React frontend uses the FastAPI contract. Vite supplies the bearer token on the server, and document parsing and model calls remain in the backend. Keep one workspace per opportunity or customer pack.

Use `GET /api/ai/config` to inspect the active provider and model states. `POST /api/ai/config/use` accepts a local `model` and a `kind` of `generation` or `embedding`. It downloads missing weights and verifies the model before saving the selection. Model switches keep the previous selection on failure. Existing knowledge vectors are scoped to the model and digest. Re-index approved sources after changing embedding models.

`POST /api/ai/config/claude` takes the model ID, `consent: true`, and an Anthropic `api_key` when no key has been saved or when replacing it. The backend checks the key against the Anthropic Models API and stores it encrypted for the Windows user. Configuration responses expose key presence only. `DELETE /api/ai/config/claude` removes the saved key and resumes Ollama generation. Anthropic handles generation only after explicit activation. No Claude request is sent during startup.

Documents shows per-file parsing results, original downloads, source blocks, extraction runs and addendum changes. An extraction can finish processing all segments and still miss a fact. Review the per-segment coverage and any parser warnings before relying on the matrix. Compliance records requirement reviews and selected-scope issue findings. Knowledge approvals control the evidence available for response drafts. Review & Export displays blocking and manual checks. Reviewer names are informational. The application uses one local operator credential and the exports are drafts.

## Typical API sequence

Prefix every route below with `/api/workspaces/{w}` after `POST /api/workspaces` and reading its returned `id`.

List active workspaces with `GET /api/workspaces` and list Trash with `GET /api/workspaces?deleted=true`. Workspace edits use `PATCH /api/workspaces/{w}` with the fields to change and an optional `expected_revision`. Legacy records start at revision 1. `DELETE /api/workspaces/{w}` moves the workspace to Trash, and `POST /api/workspaces/{w}/restore` restores it. Both accept `expected_revision` as a query parameter. A stale revision returns 409.

Empty Trash with `DELETE /api/workspaces/trash` and a JSON `expected_revisions` object mapping every displayed Trash workspace ID to its revision. It returns `deleted_count` and rejects a changed Trash snapshot with 409.

| Action | Route |
|---|---|
| Upload | `POST /documents` multipart `files`, `role=bid|knowledge|addendum`, `ocr=true`, `tables=true` |
| View | `GET /documents`, `GET /documents/{d}/blocks`, `GET /documents/{d}/original`, `GET /evidence/{b}` |
| Edit | `PATCH /documents/{d}` with `name`, `role=bid|addendum` and `expected_revision`. Keep the existing file extension. |
| Delete | `DELETE /documents/{d}?expected_revision=1` removes the file, its extraction runs and requirements supported solely by that file. Use the current revision, or 1 for a legacy document. |
| Extract | `POST /documents/{d}/extract` JSON `{ "second_pass": true }`; `GET /runs` |
| Explain | `POST /requirements/{r}/explain` saves source-checked plain-language display text without changing the review decision or original statement. |
| Compliance | `GET /requirements`, `PATCH /requirements/{r}`, `POST /requirements` for missed items with exact source evidence |
| Knowledge | Upload with role `knowledge`, `POST /documents/{d}/knowledge-approval`, `POST /knowledge/index`, `POST /knowledge/search` |
| Draft | Accept extraction first, `POST /requirements/{r}/draft`, `GET /drafts`, `PATCH /drafts/{d}` |
| Issues | `POST /issues/analyze` selected requirement IDs, `GET /issues`, `POST /issues/{i}/review` |
| Clarifications/tasks | `GET/POST /work/{kind}`, `PATCH /work/{kind}/{id}` (`task` or `clarification`) |
| Addendum | `POST /addenda/compare`, `POST /addenda/{id}/acknowledge`, `POST /documents/{d}/supersede` for full replacement only |
| Validation | `GET /validation`; `POST /approvals`, `GET /approvals` (pilot records only) |
| Exports | `GET /export/xlsx`, `/export/docx`, `/export/pdf`, `/export/json`, `/export/zip` |
| External receipt and outcome | `POST /submissions`, `POST /outcomes`, `GET /history/{kind}` |
| Audit | `GET /audit` |

The exact request/response shapes are in OpenAPI and the source. Errors: 401 token, 404 wrong workspace/item, 409 state/conflict/model busy, 422 invalid input, 503 model unavailable. Response schemas are partially inferred from untyped Python dicts; inspect real payloads and add typed frontend contracts or typed response models before production. No API will email, submit, award, or legally bind an offer. External receipt endpoint records what a human says already happened, not verification.

## File behavior and limits

PDF parsing retains bounding boxes, reading order and section context. It detects table rows and uses OCR on sparse pages and selected raster regions. Verify weak OCR against the original. DOCX parsing reads body, tables, headers, footnotes, endnotes, comments and supported images. XLSX/XLSM parsing records row and cell IDs, merged ranges, recognized column headers, formulas and cached values. Macros and formulas are never executed. Legacy XLS parsing reads values. PPTX parsing reads slide shapes, tables, notes and picture OCR. Review charts and diagrams against the original. Legacy DOC and PPT conversion is opt-in.

The parser also supports TXT, Markdown, CSV, TSV, plain and HTML EML, common raster images and one level of ZIP packaging. Email attachments require separate uploads. Unreadable, encrypted, unsupported and over-limit contents produce visible warnings or errors. Limits include 40 MiB per document, 100 MiB per upload, 250 ZIP members, 300 MiB archive expansion, 1,500 PDF pages, 2 million worksheet cells and 40 million raster pixels. Complex reading order, cross-page tables, floating shapes, equations, hidden content, and diagram relationships can require manual review. Citations check source text and locators. Human review confirms the interpretation and OCR fidelity.

## Accuracy / test evidence

```powershell
uv run pytest -q
# Offline inventory (native text, no OCR/table detection):
uv run python ..\evaluation\tools\sample_sweep.py "C:\path\RFQ-RFI-SampleData.zip"
# Detailed audit (may take substantial time):
uv run python ..\evaluation\tools\sample_sweep.py "C:\path\RFQ-RFI-SampleData.zip" --ocr --tables --out ..\.runtime\evaluation\detailed_report.json
```

The supplied 87-file archive was swept with legacy conversion enabled and OCR and table detection disabled. All 87 files were readable. The sweep found 20,917 blocks and 2,812,552 characters, with parser warnings for 34 files and OCR candidates in 12 PDFs. Backend tests exercise parsing, synthetic image OCR, API validation, deterministic model responses, exports and isolation of record IDs. The browser verification uses real Ollama models with short test documents. A labeled customer corpus, production concurrency testing and parser hardening are outside this verification.

Gold set: choose complete packs from each business domain, including addenda, scanned pages, multi-column tables and Excel questionnaires. SMEs independently label atomic obligations and precise source evidence; adjudicate disagreements. Export results as JSON, compare accepted/extracted items to gold manually (see evaluate.py for conservative exact-evidence matching). Track recall/precision/F1 by document type and category, mandatory/deadline recall, numeric value accuracy, citation location and semantic entailment, unsupported-claim rate, OCR quality, latency, and review acceptance. Proposed acceptance targets (not achieved): mandatory recall >=98%, overall recall >=95%, citation exactness >=99%, zero unsupported material commitments after review. Use held-out packs; do not train/test on same source. Every new model/parser version requires regression testing.

From the repository root, run the local benchmark with the original Wakefit PDFs and a writable fixture directory. The runner reuses generated files to keep byte-level identity across comparisons. Its phrase-based matching uses the provisional labels in `evaluation/tools/extraction_corpus.py`. It reports unmatched predictions for adjudication and measures quote agreement with parsed source text. The fixture results do not replace an independent gold review.

```powershell
$wakefit = 'C:\path\to\Conversational Ecom Bot for Making Recommendation.pdf'
$holdout = 'C:\path\to\Escalation Response and Tracking.pdf'
backend\.venv\Scripts\python.exe evaluation\tools\benchmark_extraction.py --wakefit $wakefit --holdout $holdout --work .runtime/benchmark/fixtures --out .runtime/benchmark/results.json --models qwen3.5:4b --recall
```

For a baseline replay, supply `--baseline-snapshot` with the directory containing the previous `baseline_ai.py` and `baseline_parsers.py` snapshots. Keep the model tag, fixtures and local Ollama configuration fixed. For a Wakefit-only comparison, use `--wakefit-only --models qwen3.5:4b qwen3:4b` and omit the holdout option.

Use `--annotation-packet` in place of `--models qwen3.5:4b --recall` to generate source text, source hashes, locators, parser warnings, and blank annotations without running Ollama. Add `--real-sample-root` with the unpacked sample archive directory to include the real Word, Excel and PowerPoint files. Keep the packet local. Give two reviewers separate copies and the original files without the model predictions. Each reviewer records one atomic fact per annotation with `block`, `start`, `end` (zero-based, exclusive end), `type`, `category` and `mandatory`. Review every block, including blocks with no facts, and check warnings and OCR against the original. Reconcile the two copies against the originals before using the resolved labels in an acceptance test.

### December 2026 local benchmark

In the identical-file replay on `qwen3.5:4b`, the previous pipeline completed its first Wakefit call, hit the output limit twice on the second pass and saved no results for that document.

All models in the 4,096-token Wakefit comparison fit fully in VRAM on the RTX 5060 Laptop GPU. Cold time is the model load after unloading that model. Warm time includes parsing and all extraction work after loading.

| Model | Ollama VRAM | Cold load | Warm Wakefit | Decode rate | Provisional matches |
| --- | ---: | ---: | ---: | ---: | ---: |
| `qwen3.5:4b` | 3.14 GB | 5.02 s | 14.35 s | 77.9 tokens/s | 12 of 12 |
| `qwen3:4b` | 3.18 GB | 2.33 s | 18.28 s | 97.4 tokens/s | 9 of 12 |

The final replay used the default `qwen3.5:4b` for both pipelines on eight files with matching SHA-256 hashes. It included two original Wakefit PDFs and six controlled format fixtures.

| Measure | Previous pipeline | Updated pipeline |
| --- | ---: | ---: |
| Warm corpus wall time | 265.57 s | 39.57 s |
| Provisional precision | 45/95 (47.4%) | 57/69 (82.6%) |
| Provisional recall | 45/57 (78.9%) | 57/57 (100%) |
| Provisional F1 | 59.2% | 90.5% |
| Provisional mandatory recall | 11/11 | 11/11 |
| Exact parsed-source quotes | 96/96 | 90/90 |
| Numeric fidelity proxy | 17/18 | 13/13 |
| Failed model batches | 1 | 0 |

The updated replay processed 125 of 125 segments, decoded at 75.6 tokens/s, and had a median first visible token time of 0.185 s. Precision remained below the 95% target. The source-first labels lack independent adjudication, and both Wakefit files were used during development. Citation and numeric checks measure agreement with parsed evidence. Visual OCR accuracy and semantic truth need human validation. The 12 unmatched predictions require adjudication before a hallucination count can be assigned. The independent accuracy acceptance gate remains open.

Separate real-file probes matched six selected facts across a PowerPoint, a Word document and an Excel workbook. The PowerPoint run completed. The Word and Excel runs processed all source segments but ended partial because some proposed quotes were rejected or coverage needed review. See the local JSON results in `.runtime/benchmark/` for per-file details.

### Universal extraction replay

The detailed OCR and table sweep evaluated all 87 supplied archive entries. Both versions parsed 86. The single legacy DOC returned the expected error because legacy conversion was disabled. The updated parser produced 26,895 blocks, including 8,886 table blocks and 1,975 OCR regions. The previous parser produced 26,173 blocks. The updated sweep took 169.96 seconds and flagged 41 files for inspection, up from 31. There were 574 OCR regions below the confidence threshold. Coverage counts measure parser output and warnings.

For an immediate pre-change replay, set `RFP_BENCHMARK_BACKEND` to the earlier backend snapshot directory. Unset it to use the current backend. Use the same archive and working directory for both invocations. Have Tesseract available in both environments.

```powershell
$archive = 'C:\path\RFQ-RFI-SampleData.zip'
$env:TESSERACT_CMD = 'C:\Program Files\Tesseract-OCR\tesseract.exe'
backend\.venv\Scripts\python.exe evaluation\tools\benchmark_universal.py $archive --work .runtime/universal/source-probes --out .runtime/universal/probes.json
backend\.venv\Scripts\python.exe evaluation\tools\benchmark_universal.py $archive --work .runtime/universal/source-probes --out .runtime/universal/holdout-annotation-packet.json --source-only
```

The probes include a real addendum, Word implementation scope, scanned PDF and two pages of a procurement contract, plus a controlled HTML email. Probe labels cover selected facts. Use the source-only packet and the corresponding originals for an independent, exhaustive annotation round before comparing semantic precision, recall or hallucinations across formats.

The eight-file regression used matching input hashes, the same `qwen3.5:4b` build, a 4,096-token context and recall enabled. Both runs completed all documents. Ollama reported 3.14 GB of model and context allocation entirely in VRAM.

| Measure | Before | Updated |
| --- | ---: | ---: |
| Warm corpus wall time | 58.98 s | 39.79 s |
| Cold load, one run per version | 12.22 s | 5.05 s |
| Decode throughput | 53.0 tokens/s | 76.6 tokens/s |
| Provisional precision | 57/69 (82.6%) | 57/60 (95.0%) |
| Provisional recall | 57/57 (100%) | 57/57 (100%) |
| Provisional F1 | 90.5% | 97.4% |
| Provisional mandatory recall | 11/11 | 11/11 |
| Exact parsed-source citations | 90/90 | 86/86 |
| Numeric fidelity proxy | 13/13 | 13/13 |
| Duplicate statements retained within a source scope | 0 | 0 |

The selected probes recovered 18 of 19 labels, up from 15 of 19, and 7 of 8 mandatory labels, up from 4 of 8. Warm elapsed time fell from 166.74 to 122.49 seconds. The real files accounted for 16 of 17 selected labels in the updated run. The remaining contract label combined two duties that the extractor returned as separate mandatory rows. Four real-file runs were marked partial for review. The five-case replay verified 156 of 156 parsed-source citations and retained three duplicate-statement candidates under the benchmark's local scope rule, up from one. The numeric fidelity check preserved 30 of 30 quantities in primary citations after removing list numbering, compared with 32 of 32 in the baseline. Unmatched rows need human adjudication before counting hallucinations. A separate live vision pass on the controlled scan returned two regions for review in 1.11 seconds.

The independent acceptance gate is open. The eight-file benchmark includes development regressions, the real probes have selected labels, and the cited OCR text still needs review against the page images. Local reports are in `.runtime/universal/`.

## What remains before Phase 1 production acceptance

- Independent semantic validation, OCR and table fidelity, and verification of diagrams and hard scans. Automatic addendum flags cover similar clauses with differing quantities or qualifiers. A reviewer verifies supersession and precedence. Automatic deadline/time-zone normalization is unavailable.
- Multi-user identity/SSO, RBAC and tenant isolation, encryption/keys, retention, data residency, audit protection, backup/restore, model policy and security approval. SQLite and original files are local plaintext; token is a single shared pilot credential, not strong enterprise authentication. No hardened parser sandbox/antivirus. Use PostgreSQL/pgvector and access-aware retrieval at production scale. Review dependency licenses (especially PyMuPDF); generate and scan a lockfile.
- Extraction checkpoints and review flags are stored in SQLite. The local worker uses bounded retries and can resume after restart. Multi-worker scheduling, large-batch operational testing and event, calendar or email connectors remain outside the pilot.
- Corporate/customer template-preserving form population, formal pricing controls, task automation/notifications, normalized metadata and complete submission rules, authorized approval routing and final package gate. Draft exports are new documents, not customer template replacements; PDF default font has limited glyph coverage. Approval records are explicitly pilot-only and cannot authorize release. No supplier/outbound workflow in Phase 1.
- UAT and stakeholder signoff against the full inbound scope. This is a runnable core backend, not a claim that all Must requirements have been accepted.
