import json
import logging
import os
import threading
import traceback
from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from src.alert_sender import send_failure_alert
from src.daily_health_check import run_daily_health_check
from src.monthly_automation import run_monthly_pipeline
from src.weekly_pl_automation import run_weekly_pl_automation

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_FILE = os.path.join(ROOT_DIR, "logs", "scheduler_state.json")
TZ = ZoneInfo("America/Los_Angeles")

_monthly_lock = threading.Lock()
logger = logging.getLogger("searetreat.scheduler")


def load_state(state_path: str = STATE_FILE) -> dict:
    """Load persisted scheduler state from disk."""
    if not os.path.exists(state_path):
        return {}
    try:
        with open(state_path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception as exc:
        logger.warning("Failed to read scheduler state %s: %s", state_path, exc)
        return {}


def save_state(state: dict, state_path: str = STATE_FILE) -> None:
    """Persist scheduler state atomically to disk."""
    os.makedirs(os.path.dirname(state_path), exist_ok=True)
    tmp_path = f"{state_path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp_path, state_path)


def get_previous_month_str(now: datetime = None) -> str:
    """Return previous calendar month as YYYY-MM."""
    now = now or datetime.now(TZ)
    if now.month == 1:
        return f"{now.year - 1}-12"
    return f"{now.year}-{now.month - 1:02d}"


def should_run_monthly_catchup(now: datetime, state: dict) -> bool:
    """Return True if we are past 06:00 on/after the 2nd and haven't run for previous month."""
    if now.day < 2:
        return False
    if now.day == 2 and now.hour < 6:
        return False
    target_month = get_previous_month_str(now)
    return state.get("last_monthly_target") != target_month


def run_monthly_job(now: datetime = None, state_path: str = STATE_FILE) -> bool:
    """Execute monthly automation once per target month and persist state."""
    now = now or datetime.now(TZ)
    target_month = get_previous_month_str(now)

    with _monthly_lock:
        state = load_state(state_path)
        if state.get("last_monthly_target") == target_month:
            logger.info("Monthly automation already completed for %s; skipping.", target_month)
            return False

        logger.info("Running scheduled monthly automation for %s...", target_month)
        success = run_monthly_pipeline(target_month_override=target_month, send_email=True)
        state["last_monthly_attempt_at"] = now.isoformat()
        if success:
            state["last_monthly_target"] = target_month
            state["last_monthly_status"] = "SUCCESS"
            state["last_monthly_run_at"] = now.isoformat()
        else:
            state["last_monthly_status"] = "FAILED"
        save_state(state, state_path)
        return success


def run_monthly_catchup_if_needed(now: datetime = None, state_path: str = STATE_FILE) -> bool:
    """Check if a monthly run was missed (e.g. PC asleep at 06:00 on the 2nd) and run it."""
    now = now or datetime.now(TZ)
    state = load_state(state_path)
    if should_run_monthly_catchup(now, state):
        logger.info("Missed-run catch-up triggered for %s.", get_previous_month_str(now))
        return run_monthly_job(now=now, state_path=state_path)
    return False


def run_weekly_job(now: datetime = None, state_path: str = STATE_FILE) -> bool:
    """Execute weekly & MTD P&L email report and update state."""
    now = now or datetime.now(TZ)
    state = load_state(state_path)
    try:
        run_weekly_pl_automation()
        state["last_weekly_status"] = "SUCCESS"
        state["last_weekly_run_at"] = now.isoformat()
        save_state(state, state_path)
        return True
    except Exception as exc:
        tb = traceback.format_exc()
        logger.error("Weekly P&L job failed: %s\n%s", exc, tb)
        state["last_weekly_status"] = f"FAILED: {exc}"
        state["last_weekly_run_at"] = now.isoformat()
        save_state(state, state_path)
        send_failure_alert(f"Weekly P&L Job Failed: {exc}", tb)
        return False


def run_health_job(now: datetime = None, state_path: str = STATE_FILE) -> bool:
    """Execute daily health check and update state."""
    now = now or datetime.now(TZ)
    state = load_state(state_path)
    try:
        res = run_daily_health_check(send_email=True)
        state["last_health_status"] = res.get("overall_status", "UNKNOWN")
        state["last_health_run_at"] = now.isoformat()
        save_state(state, state_path)
        return True
    except Exception as exc:
        tb = traceback.format_exc()
        logger.error("Daily health check job failed: %s\n%s", exc, tb)
        state["last_health_status"] = f"FAILED: {exc}"
        state["last_health_run_at"] = now.isoformat()
        save_state(state, state_path)
        send_failure_alert(f"Daily Health Check Failed: {exc}", tb)
        return False


def create_scheduler() -> BackgroundScheduler:
    """Create and configure the BackgroundScheduler with all Sea Retreat jobs."""
    scheduler = BackgroundScheduler(timezone=TZ)
    scheduler.add_job(
        run_health_job,
        CronTrigger(hour=8, minute=0, timezone=TZ),
        id="daily_health_check",
        name="Daily Health Check (08:00)",
        replace_existing=True,
        misfire_grace_time=3600,
    )
    scheduler.add_job(
        run_weekly_job,
        CronTrigger(day_of_week="sun", hour=6, minute=0, timezone=TZ),
        id="weekly_pl_report",
        name="Weekly & MTD P&L Report (Sun 06:00)",
        replace_existing=True,
        misfire_grace_time=3600,
    )
    scheduler.add_job(
        run_monthly_job,
        CronTrigger(day=2, hour=6, minute=0, timezone=TZ),
        id="monthly_automation",
        name="Monthly Payout & Melio Automation (2nd 06:00)",
        replace_existing=True,
        misfire_grace_time=86400,
    )
    scheduler.add_job(
        run_monthly_catchup_if_needed,
        IntervalTrigger(hours=1),
        id="monthly_catchup_check",
        name="Monthly Missed-Run Catch-Up Check (Hourly)",
        replace_existing=True,
    )
    return scheduler
