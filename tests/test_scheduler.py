import json
from datetime import datetime
from zoneinfo import ZoneInfo
from unittest.mock import patch

from src.scheduler import (
    load_state,
    save_state,
    get_previous_month_str,
    should_run_monthly_catchup,
    run_monthly_job,
    run_weekly_job,
    run_health_job,
    create_scheduler,
)

TZ = ZoneInfo("America/Los_Angeles")


def test_get_previous_month_str():
    assert get_previous_month_str(datetime(2026, 12, 2, 6, 0, tzinfo=TZ)) == "2026-11"
    assert get_previous_month_str(datetime(2026, 1, 2, 6, 0, tzinfo=TZ)) == "2025-12"


def test_should_run_monthly_catchup_rules():
    # Before the 2nd of the month -> False
    assert should_run_monthly_catchup(datetime(2026, 12, 1, 10, 0, tzinfo=TZ), {}) is False
    # On the 2nd before 06:00 -> False
    assert should_run_monthly_catchup(datetime(2026, 12, 2, 5, 59, tzinfo=TZ), {}) is False
    # On the 2nd at/after 06:00 when not yet run -> True
    assert should_run_monthly_catchup(datetime(2026, 12, 2, 6, 0, tzinfo=TZ), {}) is True
    # Later in the month when not yet run -> True
    assert should_run_monthly_catchup(datetime(2026, 12, 10, 12, 0, tzinfo=TZ), {}) is True
    # Already run for 2026-11 -> False
    assert should_run_monthly_catchup(
        datetime(2026, 12, 10, 12, 0, tzinfo=TZ),
        {"last_monthly_target": "2026-11"},
    ) is False


def test_run_monthly_job_updates_state_and_prevents_duplicates(tmp_path):
    state_file = str(tmp_path / "scheduler_state.json")
    now = datetime(2026, 12, 2, 6, 5, tzinfo=TZ)

    with patch("src.scheduler.run_monthly_pipeline", return_value=True) as mock_pipeline:
        ok1 = run_monthly_job(now=now, state_path=state_file)
        ok2 = run_monthly_job(now=now, state_path=state_file)

    assert ok1 is True
    assert ok2 is False  # Already ran for 2026-11
    assert mock_pipeline.call_count == 1
    mock_pipeline.assert_called_once_with(target_month_override="2026-11", send_email=True)

    saved = load_state(state_file)
    assert saved["last_monthly_target"] == "2026-11"
    assert saved["last_monthly_status"] == "SUCCESS"


def test_run_weekly_and_health_jobs_update_state(tmp_path):
    state_file = str(tmp_path / "scheduler_state.json")
    now = datetime(2026, 12, 6, 6, 0, tzinfo=TZ)

    with patch("src.scheduler.run_weekly_pl_automation") as mock_weekly:
        with patch("src.scheduler.run_daily_health_check", return_value={"overall_status": "GREEN"}):
            assert run_weekly_job(now=now, state_path=state_file) is True
            assert run_health_job(now=now, state_path=state_file) is True

    mock_weekly.assert_called_once()
    saved = load_state(state_file)
    assert saved["last_weekly_status"] == "SUCCESS"
    assert saved["last_health_status"] == "GREEN"


def test_create_scheduler_registers_expected_jobs():
    sched = create_scheduler()
    job_ids = {job.id for job in sched.get_jobs()}
    assert {"daily_health_check", "weekly_pl_report", "monthly_automation", "monthly_catchup_check"}.issubset(job_ids)
