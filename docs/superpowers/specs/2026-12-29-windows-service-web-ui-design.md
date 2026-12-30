# Sea Retreat Local Windows Service & Web UI Design

**Date:** 2026-12-29
**Status:** Approved

## Goal
Migrate scheduled Sea Retreat P&L, health check, and month-end Melio invoice automation from the Raspberry Pi (`mypi`) to a reliable Windows Service on the local PC, paired with a simple local web UI at `http://searetreat.local:8085` for on-demand P&L generation and month-end invoice dispatch.

## Architecture Overview
A single Python process (`src/web_app.py`) hosts both:
1. **FastAPI + Uvicorn** web server bound to `127.0.0.1:8085` (resolved via `127.0.0.1 searetreat.local` in `C:\Windows\System32\drivers\etc\hosts`).
2. **APScheduler (`BackgroundScheduler`)** running the three recurring jobs in-process with `America/Los_Angeles` timezone and persistent state in `logs/scheduler_state.json`.

The process runs under a native Windows Service (`SeaRetreatService`) with Automatic startup, working directory `C:\Users\lucas\source\repos\searetreat_gemini`, and log output to `logs/service.log`. Once verified on the PC, the `searetreat-*` systemd timers on `mypi` are disabled and stopped to prevent duplicate dispatches.

---

## Components

### 1. Web UI & API (`src/web_app.py`, `src/templates/index.html`)
Single-page HTML/CSS/JS UI served locally by FastAPI (no external CDN dependencies) with three panels:

- **Build P&L (Dry Run — Never Emails):**
  - Mode 1: **By Month (`YYYY-MM`)** → calls `calculate_pl_for_month(year, month, output_dir="722 Milwaukee", send_email=False)`.
  - Mode 2: **Custom Date Range (`start_date`, `end_date`)** → calls `calculate_pl_for_date_range(start_str, end_str, label)`.
  - Renders summary metrics (Gross Revenue, Net Accommodation Rent, Platform Fees, PM Payout, Cleaner Payout, 3% Credit Card Fee, Net Owner Income), itemized reservation rows, and a CSV download link.

- **Month-End Invoices & Melio Dispatch:**
  - Month picker (`YYYY-MM`, defaulting to previous calendar month).
  - **Preview Invoices (No Email):** Generates P&L CSV, Melio Batch CSV, and both PDFs (`Invoice_Sondra_Owens_CLEAN-PAYOUT-*.pdf`, `Invoice_Gigi_PM_PM-PAYOUT-*.pdf`) and returns clickable view/download links.
  - **Send Invoices to Melio & Owner:** Requires explicit browser confirmation (`confirm(...)`) and explicit `confirm_send: true` flag in the POST payload before calling `run_monthly_pipeline(target_month_override=..., send_email=True)`. Displays delivery confirmation.

- **Service & Scheduler Status:**
  - Displays next scheduled run times, last run timestamps/outcomes from `logs/scheduler_state.json`, a **"Run Health Check"** button, and recent lines from `logs/monthly_automation.log` and `logs/service.log`.

- **API Endpoints:**
  - `GET /` — Serves the dashboard HTML.
  - `POST /api/pl/month` — `{ "month": "YYYY-MM" }` → JSON summary + rows + file URLs.
  - `POST /api/pl/range` — `{ "start_date": "YYYY-MM-DD", "end_date": "YYYY-MM-DD" }` → JSON summary + rows + file URL.
  - `POST /api/invoices/preview` — `{ "month": "YYYY-MM" }` → generates CSVs/PDFs (`send_email=False`), returns file URLs & totals.
  - `POST /api/invoices/send` — `{ "month": "YYYY-MM", "confirm_send": true }` → runs full pipeline with `send_email=True`.
  - `POST /api/healthcheck` — runs `run_daily_health_check(send_email=False)` and returns component statuses.
  - `GET /api/status` — returns scheduler jobs, next run times, `scheduler_state.json`, and recent log tail.
  - `GET /files/{filename}` — safely serves generated `.csv` and `.pdf` files from `722 Milwaukee/` (path-traversal guarded).

### 2. Background Scheduler (`src/scheduler.py`)
- **Jobs (`America/Los_Angeles`):**
  - `daily_health_check`: Daily at `08:00` → `run_daily_health_check(send_email=True)`.
  - `weekly_pl_report`: Every Sunday at `06:00` → `run_weekly_pl_automation()`.
  - `monthly_automation`: 2nd of each month at `06:00` → `run_monthly_pipeline(send_email=True)`.
- **Missed-Run Catch-Up & Idempotency:**
  - Persists `last_monthly_target` (e.g., `"2026-11"`), `last_weekly_date`, and `last_health_date` in `logs/scheduler_state.json`.
  - On startup (and via periodic check), if the current date is on or after the 2nd of the month (past `06:00`) and `last_monthly_target` does not match the previous month (`YYYY-MM`), triggers `run_monthly_pipeline` once and updates `scheduler_state.json` on success.
  - Protects against duplicate Melio dispatches for the same target month.

### 3. Windows Service & Local Host Setup (`scripts/install_windows_service.ps1`)
- Installs dependencies (`fastapi`, `uvicorn`, `apscheduler`, `httpx` for testing) into the local Python environment (or `.venv`).
- Adds `127.0.0.1 searetreat.local` to `C:\Windows\System32\drivers\etc\hosts` (idempotent).
- Registers `SeaRetreatService` (via `nssm` or `pywin32`) set to Automatic startup, running `python -m uvicorn src.web_app:app --host 127.0.0.1 --port 8085` with working directory `C:\Users\lucas\source\repos\searetreat_gemini`.
- Disables `searetreat-automation.timer`, `searetreat-weekly-pl.timer`, and `searetreat-healthcheck.timer` on `mypi`.

---

## Error Handling & Verification
- API routes catch exceptions, log tracebacks, and return HTTP 400/500 JSON `{ "error": "..." }` cleanly to the UI.
- Background job exceptions trigger `send_failure_alert(...)` and record `"FAILED"` in `logs/scheduler_state.json`.
- **Testing:** `pytest` suite covering:
  - `POST /api/pl/month` and `POST /api/pl/range` (mocking `fetch_reservations`).
  - `POST /api/invoices/preview` (asserts `send_email=False`) and `POST /api/invoices/send` (asserts `confirm_send=True` required).
  - `/files/{filename}` path-traversal rejection.
  - `src/scheduler.py` missed-run catch-up and duplicate-send prevention.
