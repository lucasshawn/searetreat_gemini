# Sea Retreat Windows Service & Local Web UI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build and deploy a local FastAPI web UI + APScheduler background service at `http://searetreat.local:8085` running as a Windows Service (`SeaRetreatService`), replacing the Raspberry Pi systemd timers.

**Architecture:** A single Python FastAPI application (`src/web_app.py`) serves a single-page HTML/JS dashboard (`src/templates/index.html`) and runs an `APScheduler` `BackgroundScheduler` (`src/scheduler.py`) in its lifespan context. Persistent state in `logs/scheduler_state.json` prevents duplicate monthly dispatches and catches up missed runs. A PowerShell installer (`scripts/install_windows_service.ps1`) configures `searetreat.local` in the Windows `hosts` file and registers `SeaRetreatService` via NSSM.

**Tech Stack:** Python 3.14, FastAPI, Uvicorn, APScheduler, httpx (tests), NSSM, PowerShell.

## Global Constraints
- Bind strictly to `127.0.0.1:8085` (`searetreat.local`).
- P&L dry-run endpoints must NEVER send emails (`send_email=False`).
- `POST /api/invoices/send` must require `confirm_send: true` in the JSON body.
- `/files/{filename}` must only serve `.csv` and `.pdf` files from `722 Milwaukee/` and reject path traversal.
- Preserve all existing P&L, invoice, and 3% credit card fee logic.

---

### Task 1: Dependencies (`requirements.txt`)
**Files:**
- Create: `requirements.txt`

- [ ] **Step 1: Create `requirements.txt`**
```text
reportlab>=4.0.0
pillow>=10.0.0
fastapi>=0.115.0
uvicorn>=0.32.0
apscheduler>=3.10.4
httpx>=0.27.0
pytest>=8.0.0
```
- [ ] **Step 2: Install dependencies with pip**
Run: `pip install -r requirements.txt`
Expected: Exit code 0, all packages installed.

- [ ] **Step 3: Commit**
```bash
git add requirements.txt
git commit -m "chore: add requirements.txt for web UI and scheduler"
```

---

### Task 2: Background Scheduler & Missed-Run Catch-Up (`src/scheduler.py`)
**Files:**
- Create: `src/scheduler.py`
- Test: `tests/test_scheduler.py`

**Interfaces:**
- `load_state(state_path=STATE_FILE) -> dict`
- `save_state(state, state_path=STATE_FILE) -> None`
- `get_previous_month_str(today=None) -> str`
- `should_run_monthly_catchup(now, state) -> bool`
- `run_monthly_job(now=None, state_path=STATE_FILE) -> bool`
- `run_weekly_job(now=None, state_path=STATE_FILE) -> bool`
- `run_health_job(now=None, state_path=STATE_FILE) -> bool`
- `create_scheduler() -> BackgroundScheduler`

- [ ] **Step 1: Write failing tests in `tests/test_scheduler.py`**
Test `should_run_monthly_catchup` (before 2nd, on 2nd before 6am, on 2nd after 6am when not yet run, on 2nd after 6am when already run for that month) and `run_monthly_job` idempotency + state update.

- [ ] **Step 2: Run tests to verify failure**
Run: `pytest tests/test_scheduler.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'src.scheduler'`).

- [ ] **Step 3: Implement `src/scheduler.py`**
Implement state persistence, `America/Los_Angeles` cron triggers (Daily 08:00, Sunday 06:00, 2nd-of-month 06:00), missed-run catch-up on startup/hourly check, and failure alerting via `send_failure_alert`.

- [ ] **Step 4: Run tests to verify pass**
Run: `pytest tests/test_scheduler.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**
```bash
git add src/scheduler.py tests/test_scheduler.py
git commit -m "feat: add APScheduler background scheduler with missed-run catch-up"
```

---

### Task 3: FastAPI Web App & Single-Page Dashboard (`src/web_app.py`, `src/templates/index.html`)
**Files:**
- Create: `src/web_app.py`
- Create: `src/templates/index.html`
- Test: `tests/test_web_app.py`

**Interfaces:**
- `app` (FastAPI instance)
- `GET /`, `GET /api/status`, `POST /api/pl/month`, `POST /api/pl/range`, `POST /api/invoices/preview`, `POST /api/invoices/send`, `POST /api/healthcheck`, `GET /files/{filename}`

- [ ] **Step 1: Write failing tests in `tests/test_web_app.py`**
Test `GET /`, `POST /api/pl/month` (mocked `fetch_reservations`, `send_email=False`), `POST /api/pl/range`, `POST /api/invoices/preview`, `POST /api/invoices/send` (rejects without `confirm_send: true`, succeeds with `confirm_send: true`), `GET /files/../.env` (rejected with 400/404), and `GET /api/status`.

- [ ] **Step 2: Run tests to verify failure**
Run: `pytest tests/test_web_app.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'src.web_app'`).

- [ ] **Step 3: Implement `src/web_app.py` and `src/templates/index.html`**
Implement all API routes, lifespan scheduler start/stop, safe file serving from `722 Milwaukee/`, and clean vanilla HTML/CSS/JS dashboard.

- [ ] **Step 4: Run tests to verify pass**
Run: `pytest tests/test_web_app.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**
```bash
git add src/web_app.py src/templates/index.html tests/test_web_app.py
git commit -m "feat: add FastAPI web app and local dashboard UI"
```

---

### Task 4: Windows Service Installer & Pi Cutover (`scripts/install_windows_service.ps1`)
**Files:**
- Create: `scripts/install_windows_service.ps1`

- [ ] **Step 1: Write `scripts/install_windows_service.ps1`**
Idempotently adds `127.0.0.1 searetreat.local` to `C:\Windows\System32\drivers\etc\hosts`, installs `nssm` via `winget` if missing, registers/updates `SeaRetreatService` with `AppDirectory`, `AppStdout`/`AppStderr` (`logs/service.log`), `Start=SERVICE_AUTO_START`, and starts the service.

- [ ] **Step 2: Commit installer script**
```bash
git add scripts/install_windows_service.ps1
git commit -m "feat: add Windows Service and hosts installer script"
```

- [ ] **Step 3: Run full test suite**
Run: `pytest`
Expected: All tests PASS.

- [ ] **Step 4: Install Windows Service & disable `mypi` timers**
Run `scripts/install_windows_service.ps1` (elevated) and verify `http://searetreat.local:8085/api/status`. Disable `searetreat-automation.timer`, `searetreat-weekly-pl.timer`, and `searetreat-healthcheck.timer` on `mypi`.
