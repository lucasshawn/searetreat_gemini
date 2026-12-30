import logging
import os
import re
import threading
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from src.daily_health_check import run_daily_health_check
from src.hospitable_api import load_env
from src.monthly_automation import run_monthly_pipeline
from src.pl_calculator import calculate_pl_for_month
from src.scheduler import (
    STATE_FILE,
    create_scheduler,
    load_state,
    run_monthly_catchup_if_needed,
)
from src.weekly_pl_automation import calculate_pl_for_date_range

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTPUT_DIR = os.path.join(ROOT_DIR, "722 Milwaukee")
TEMPLATE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates", "index.html")
LOG_FILES = [
    os.path.join(ROOT_DIR, "logs", "monthly_automation.log"),
    os.path.join(ROOT_DIR, "logs", "service.log"),
]

logger = logging.getLogger("searetreat.web")
_scheduler = None


class MonthRequest(BaseModel):
    month: str


class RangeRequest(BaseModel):
    start_date: str
    end_date: str


class SendInvoicesRequest(BaseModel):
    month: str
    confirm_send: bool = False


def _parse_month(month_str: str) -> tuple[int, int]:
    if not re.match(r"^\d{4}-\d{2}$", month_str.strip()):
        raise HTTPException(status_code=400, detail="Invalid month format. Expected YYYY-MM.")
    year_s, month_s = month_str.strip().split("-")
    year, month = int(year_s), int(month_s)
    if not (1 <= month <= 12):
        raise HTTPException(status_code=400, detail="Month must be between 01 and 12.")
    return year, month


def _parse_date(date_str: str, label: str) -> datetime:
    try:
        return datetime.strptime(date_str.strip(), "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid {label}. Expected YYYY-MM-DD.")


def _file_url(path: str) -> str:
    return f"/files/{os.path.basename(path)}"


def _read_log_tail(max_lines: int = 40) -> list[str]:
    lines: list[str] = []
    for path in LOG_FILES:
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    tail = f.readlines()[-max_lines:]
                lines.append(f"=== {os.path.basename(path)} ===")
                lines.extend(line.rstrip("\r\n") for line in tail)
            except Exception as exc:
                lines.append(f"=== {os.path.basename(path)} (unreadable: {exc}) ===")
    return lines[-max_lines:]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _scheduler
    load_env()
    _scheduler = create_scheduler()
    _scheduler.start()
    if not os.getenv("PYTEST_CURRENT_TEST"):
        threading.Thread(target=run_monthly_catchup_if_needed, daemon=True).start()
    try:
        yield
    finally:
        if _scheduler and _scheduler.running:
            _scheduler.shutdown(wait=False)


app = FastAPI(title="Sea Retreat P&L & Invoice Automation", lifespan=lifespan)


@app.get("/", response_class=HTMLResponse)
def index():
    with open(TEMPLATE_PATH, "r", encoding="utf-8") as f:
        return HTMLResponse(content=f.read())


@app.post("/api/pl/month")
def build_pl_month(req: MonthRequest):
    year, month = _parse_month(req.month)
    load_env()
    res = calculate_pl_for_month(year, month, output_dir=OUTPUT_DIR, send_email=False)
    return {
        "label": f"{res['month_name']} {res['year']}",
        "totals": res["totals"],
        "rows": res["rows"],
        "csv_url": _file_url(res["csv_path"]),
        "melio_csv_url": _file_url(res["melio_csv_path"]),
        "email_sent": False,
    }


@app.post("/api/pl/range")
def build_pl_range(req: RangeRequest):
    start_dt = _parse_date(req.start_date, "start_date")
    end_dt = _parse_date(req.end_date, "end_date")
    if end_dt < start_dt:
        raise HTTPException(status_code=400, detail="end_date must be on or after start_date.")
    load_env()
    label = f"Custom_{req.start_date}_to_{req.end_date}"
    res = calculate_pl_for_date_range(req.start_date, req.end_date, label)
    return {
        "label": f"{req.start_date} to {req.end_date}",
        "totals": res["totals"],
        "rows": res["rows"],
        "csv_url": _file_url(res["csv_path"]),
        "email_sent": False,
    }


@app.post("/api/invoices/preview")
def preview_invoices(req: MonthRequest):
    year, month = _parse_month(req.month)
    load_env()
    res = calculate_pl_for_month(year, month, output_dir=OUTPUT_DIR, send_email=False)
    invoices = [
        {
            "invoice_number": inv[0],
            "vendor": inv[1],
            "amount": inv[2],
            "url": _file_url(inv[3]),
        }
        for inv in res.get("invoices", [])
    ]
    return {
        "label": f"{res['month_name']} {res['year']}",
        "totals": res["totals"],
        "csv_url": _file_url(res["csv_path"]),
        "melio_csv_url": _file_url(res["melio_csv_path"]),
        "invoices": invoices,
        "email_sent": False,
    }


@app.post("/api/invoices/send")
def send_invoices(req: SendInvoicesRequest):
    _parse_month(req.month)
    if not req.confirm_send:
        raise HTTPException(status_code=400, detail="Explicit confirmation (confirm_send=true) is required.")
    load_env()
    success = run_monthly_pipeline(target_month_override=req.month, send_email=True)
    if not success:
        raise HTTPException(status_code=500, detail="Monthly invoice pipeline failed. Check logs.")
    return {"success": True, "month": req.month, "message": f"Invoices for {req.month} dispatched to Melio and owner."}


@app.post("/api/healthcheck")
def trigger_healthcheck():
    load_env()
    res = run_daily_health_check(send_email=False)
    return res


@app.get("/api/status")
def get_status():
    jobs = []
    if _scheduler:
        for job in _scheduler.get_jobs():
            jobs.append({
                "id": job.id,
                "name": job.name,
                "next_run": job.next_run_time.isoformat() if job.next_run_time else None,
            })
    return {
        "jobs": jobs,
        "state": load_state(STATE_FILE),
        "logs": _read_log_tail(),
    }


@app.get("/files/{filename}")
def download_file(filename: str):
    if os.path.basename(filename) != filename or ".." in filename:
        raise HTTPException(status_code=400, detail="Invalid filename.")
    _, ext = os.path.splitext(filename.lower())
    if ext not in {".csv", ".pdf"}:
        raise HTTPException(status_code=400, detail="Unsupported file type.")
    base_dir = os.path.realpath(OUTPUT_DIR)
    full_path = os.path.realpath(os.path.join(base_dir, filename))
    if not full_path.startswith(base_dir + os.sep) or not os.path.isfile(full_path):
        raise HTTPException(status_code=404, detail="File not found.")
    media_type = "application/pdf" if ext == ".pdf" else "text/csv"
    return FileResponse(full_path, media_type=media_type, filename=filename)
