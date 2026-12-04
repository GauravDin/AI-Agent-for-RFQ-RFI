# AI-Agent-for-RFQ-RFI

## Bid Workspace (AI Agent for RFQ / RFI)

Bid Workspace is a Windows application for inbound RFP, RFQ and RFI review. It uses a React + Vite frontend and a FastAPI backend with SQLite, local Ollama models, and optional Anthropic Claude generation. It covers document intake, cited requirement review, approved knowledge, response drafts, addenda, tasks, clarifications, validation, approvals, exports and audit history.

---

## Repository Structure

- `start.bat` / `scripts/start.ps1` — one-click Windows launcher that checks/installs prerequisites, creates the Python virtual environment, installs dependencies, pulls Ollama models, and starts both services.
- `backend/` — FastAPI API, document parsers (PDF/DOCX/XLSX/PPTX/OCR/EML/ZIP), SQLite store, and model pipeline. `backend/tests/` contains the pytest suite. See the [backend guide](backend/README.md).
- `frontend/` — React + TypeScript + Vite web application (`http://127.0.0.1:5173`).
- `tests/` — HTTP integration and browser checks against a running app.
- `evaluation/` — extraction audits, benchmarks, and sample reports. Evaluation scripts are under `evaluation/tools/`.
- `.runtime/` — local launcher state, service logs, verification outputs, and retained benchmark evidence. The default workspace database is under `backend/data/`.

---

## Prerequisites

| Component | Requirement |
| --- | --- |
| **OS** | Windows 10/11 (PowerShell + `winget` for automated setup via `start.bat`) |
| **Python** | 3.11 – 3.14 (3.12 recommended) |
| **Node.js** | 22.12.0 or later |
| **Ollama** | Local LLM runtime (`qwen3.5:4b` and `qwen3-embedding:4b`, ~6 GB total storage) |
| **Tesseract OCR** | With `eng` trained data (optional `OCR_LANG` for additional languages) |

> When using `start.bat`, missing Python, Node.js, Ollama, or Tesseract packages are installed automatically via Windows Package Manager (`winget`).

---

## Quick Start (Windows Launcher)

### Launch the Application

```powershell
git clone https://github.com/GauravDin/AI-Agent-for-RFQ-RFI.git
cd AI-Agent-for-RFQ-RFI
.\start.bat
```

Or double-click `start.bat`.

The launcher checks for compatible Python, Node.js, Ollama and Tesseract, and uses Windows Package Manager to install missing programs. Windows may ask for installer approval.

The default generation and embedding models are `qwen3.5:4b` and `qwen3-embedding:4b`. They need about 6 GB of model storage together. Startup warms the generation model when it launches the backend. Later starts reuse installed dependencies and available models. If the backend code has changed, the launcher refreshes its running backend after model operations finish.

### Service Addresses

| Service | Address |
| --- | --- |
| Frontend | [http://127.0.0.1:5173](http://127.0.0.1:5173) |
| Backend API | [http://127.0.0.1:8000/api](http://127.0.0.1:8000/api) |
| API testing | [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs) |

### Launcher Options and Troubleshooting

Use `start.bat -NoBrowser` to run the same checks without opening a tab.

If a port belongs to another application, the launcher identifies its process ID. After closing that application, retry startup.

Startup, installation and service logs are in `.runtime/logs/`.

### Data Directory Configuration

The launcher reuses an existing `backend/data` database or a single legacy `data` database at the repository root. If both exist, set `RFP_DATA_DIR` to the intended dataset before starting. Relative overrides resolve from `backend/`.

### OCR and Legacy Document Configuration

Set `OCR_LANG` to the installed OCR languages if English is insufficient.

Set `ENABLE_LEGACY_CONVERSION=1` only when you need to use LibreOffice for trusted legacy `.doc` or `.ppt` files.

---

## Manual Startup (Without `start.bat`)

If you prefer to start Ollama, the backend, and the frontend manually in separate terminals, share the same `RFP_API_TOKEN` across both the backend and frontend processes so the Vite proxy can authenticate API calls:

### 1. Start Ollama and pull the default models:

```powershell
ollama serve
ollama pull qwen3.5:4b
ollama pull qwen3-embedding:4b
```

### 2. Start the FastAPI backend (from `backend/`):

```powershell
cd backend

python -m venv .venv

.\.venv\Scripts\python.exe -c "import tomllib, subprocess, sys; deps=tomllib.load(open('pyproject.toml','rb'))['project']['dependencies']; subprocess.check_call([sys.executable,'-m','pip','install',*deps])"

$env:RFP_API_TOKEN = "your-local-dev-token"
$env:RFP_DATA_DIR = "data"

.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

*(Alternatively, use `uv sync --python 3.12` and `uv run uvicorn main:app --host 127.0.0.1 --port 8000`; see [backend/README.md](backend/README.md).)*

### 3. Start the React + Vite frontend (in a second terminal, from `frontend/`):

```powershell
cd frontend

npm ci

$env:RFP_API_TOKEN = "your-local-dev-token"

npm run dev
```

### 4. Open the Application

Open [http://127.0.0.1:5173](http://127.0.0.1:5173) in your browser.

---

## AI Configuration

### Ollama Models

In **AI Configuration → Ollama**, choose **Use** beside a generation model such as `gemma4:12b` or a local embedding model such as `qwen3-embedding:0.6b`. The backend downloads missing weights, checks that the model loads, and saves each selection separately. Gemma 4 12B can offload to CPU on an 8 GB GPU. After changing the embedding model, use **Index approved sources** in each workspace’s Knowledge section to refresh vectors.

### Cloud Models

In **AI Configuration → Cloud Models**, paste an Anthropic API key, acknowledge the data and billing notice, then select **Use** beside Claude Opus 5.5 or Claude Sonnet 5.5. The backend validates model access before activation and encrypts the key for the current Windows user. The active generation model handles extraction, issue analysis, and drafts. Claude receives selected excerpts and, when visual review runs, selected page images. Document parsing and embeddings stay local. Select an Ollama generation model to switch back, or choose **Remove Claude key** to disconnect Claude and restore the previous local selection.

### Extraction and Model Settings

The default extraction settings are a 4,096-token context, a 1,280-token output ceiling, a 75-second stream idle timeout, a 180-second generation deadline and a 15-minute keep-alive.

Override them with `RFP_CONTEXT`, `RFP_OUTPUT`, `RFP_STREAM_IDLE`, `RFP_MODEL_DEADLINE` and `RFP_KEEP_ALIVE` before starting.

Larger issue-analysis and drafting requests can use their existing evidence scope with up to 16,384 tokens of context by default.

`RFP_REASONING=off` disables selective thinking in recall, and `RFP_WARMUP=0` skips startup warm-up.

`RFP_LLM` sets the first-run default when no selection exists.

Changes to launcher environment settings take effect on a new service launch.

### Extraction Runs and Source Parsing

**Documents → Extraction runs** shows committed progress, failures by stage, and how each source segment was handled.

Interrupted runs and partial runs with failed batches can resume from saved checkpoints.

For existing files, **Refresh source parsing** applies the current parser and retains earlier evidence links and run history.

### Visual Review

The recall pass can check a flagged PDF page or raster frame with a local vision-capable model, then surface regions for manual inspection.

Set `RFP_VISUAL_REVIEW=auto` for weak OCR regions, `always` to sample every eligible document, or `off` to disable it.

`RFP_VISUAL_PAGES` limits inspection to 0–5 pages or frames per document and defaults to 1.

### Requirement Evidence and Compliance Review

Requirement evidence links to parsed source text.

Identical source selections and settings reuse a completed run.

Extraction also checks retained requirements when a model or source revision changes.

The Compliance view flags historical duplicates and potential conflicts for review.

Existing review decisions remain attached to their original evidence.

---

## Manage Workspaces

Create, search, open, edit, and delete opportunities from **Workspaces**. **Overview** also provides edit and delete controls.

Deleting an opportunity moves it to **Trash**. The workspace and its records become accessible again when restored.

Edit, delete, and restore actions are recorded in the workspace audit log.

---

## API Credentials

### Authentication

Vite adds the bearer credential on the server. Start the application through the launcher so both services use the same credential.

For direct API testing, run `start.bat -ShowApiToken` in a private terminal and enter the token in Swagger's **Authorize** dialog.

HTTP clients send `Authorization: Bearer `.

The generated credential is encrypted for the current Windows account using DPAPI.

If you start with a custom `RFP_API_TOKEN`, use that same value for API testing.

### Pilot Limitations

- This is a loopback-only, single-operator pilot.
- Exports are drafts for human review.
- The application can record an external submission receipt.
- An authorized operator completes the actual submission outside the application.

---

## Verification

Run the test commands from the repository root.

For live tests, launch with `RFP_DATA_DIR` set to a disposable directory before running the HTTP or browser scripts. They create test workspaces in the active database.

```powershell
backend\.venv\Scripts\python.exe -m pip install pytest

$env:TESSERACT_CMD = 'C:\Program Files\Tesseract-OCR\tesseract.exe'
$env:RFP_DATA_DIR = Join-Path $PWD '.runtime/test-data'

backend\.venv\Scripts\python.exe -m pytest -q backend\tests

npm.cmd --prefix frontend run build

.\start.bat -NoBrowser

backend\.venv\Scripts\python.exe tests\integration.py

npm.cmd install --prefix .runtime/browser-test --no-audit --no-fund playwright-core

node tests\browser.mjs
```

The browser test uses installed Microsoft Edge and the configured local models. Set `RFP_TEST_BROWSER=chrome` to use installed Google Chrome. Screenshots are saved under `.runtime/browser-test/artifacts/`. For a separate running instance, set `RFP_TEST_URL` to its frontend URL and `RFP_TEST_API_URL` to its backend URL. See the [backend guide](backend/README.md) for parser coverage, evaluation, and pilot limitations.
