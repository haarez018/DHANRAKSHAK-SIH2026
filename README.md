# DHANRAKSHAK

Cybercrime complaint-intelligence engine — see [SPEC.md](SPEC.md) for the full build contract. This README covers only how to run what's built.

> **SYNTHETIC DEMO DATA.** The bundled dataset is fake, patterned on publicly reported Maharashtra fraud trends. See SPEC §2.

## Requirements

- Python 3.11+ (developed and tested against 3.14; 3.11 is the fallback if any dependency misbehaves on the newest interpreter — see [Python version notes](#python-version-notes) below).
- Node 20+ *(added when frontend lands in §11.8)*.

## Setup

From the repo root:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env
```

Edit `.env` if you want to switch `LLM_BACKEND` to `claude` (then set `ANTHROPIC_API_KEY`). Default is `ollama`.

## Run the backend

```powershell
$env:PYTHONPATH = (Get-Location).Path
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Then:

```powershell
curl http://127.0.0.1:8000/health
# {"status":"ok"}
```

## Python version notes

The `requirements.txt` pins current stable versions that install cleanly on Python 3.14. If a future dependency update ships without a 3.14 wheel and blocks the install, fall back to a 3.11 venv:

```powershell
py -3.11 -m venv .venv-311
.\.venv-311\Scripts\python.exe -m pip install -r requirements.txt
```

Everything else (config, run commands) is identical.

## Build status

Right now this repo contains only §11.1 (scaffold) + the `/health` route. Components 1–3, the synthetic dataset generator, the API, and the frontend are not yet implemented — build order and acceptance tests are in [SPEC.md §11](SPEC.md#11-build-order-follow-this-sequence).
