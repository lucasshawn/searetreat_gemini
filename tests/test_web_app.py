import os
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from src.web_app import app


@pytest.fixture
def sample_reservations():
    return [
        {
            "code": "HA-TEST1",
            "platform": "homeaway",
            "guest": {"first_name": "Jane", "last_name": "Doe"},
            "arrival_date": "2026-11-10T16:00:00-08:00",
            "departure_date": "2026-11-13T11:00:00-08:00",
            "status": "accepted",
            "reservation_status": {"current": {"category": "accepted"}},
            "nights": 3,
            "guests": {"total": 4},
            "financials": {
                "host": {
                    "accommodation": {"amount": 100000},
                    "discounts": [],
                    "adjustments": [],
                    "guest_fees": [{"amount": 20000, "label": "Cleaning fee"}],
                    "host_fees": [{"amount": -5000}],
                    "taxes": [],
                }
            },
            "notes": "",
        }
    ]


def test_dashboard_html_serves():
    with TestClient(app) as client:
        resp = client.get("/")
        assert resp.status_code == 200
        assert "Sea Retreat" in resp.text
        assert "Build P&L" in resp.text
        assert "pl-history-chart" in resp.text
        assert "/api/pl/history" in resp.text


def test_pl_month_dry_run_never_emails(tmp_path, sample_reservations):
    with patch("src.web_app.OUTPUT_DIR", str(tmp_path)):
        with patch("src.pl_calculator.fetch_reservations", return_value=sample_reservations):
            with TestClient(app) as client:
                resp = client.post("/api/pl/month", json={"month": "2026-11"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["totals"]["net_acc"] == 1000.00
    assert data["totals"]["pm_total"] == 150.00
    assert data["totals"]["cleaner_total"] == 200.00
    assert data["email_sent"] is False
    assert data["csv_url"].startswith("/files/")


def test_pl_range_dry_run(tmp_path, sample_reservations):
    with patch("src.weekly_pl_automation.ROOT_DIR", str(tmp_path)):
        with patch("src.weekly_pl_automation.load_env"):
            with patch("src.weekly_pl_automation.load_pat", return_value="pat"):
                with patch("src.weekly_pl_automation.fetch_reservations", return_value=sample_reservations):
                    with TestClient(app) as client:
                        resp = client.post(
                            "/api/pl/range",
                            json={"start_date": "2026-11-01", "end_date": "2026-11-30"},
                        )
    assert resp.status_code == 200
    data = resp.json()
    assert data["totals"]["net_acc"] == 1000.00
    assert data["csv_url"].startswith("/files/")


def test_invoices_preview_does_not_send_email(tmp_path, sample_reservations):
    with patch("src.web_app.OUTPUT_DIR", str(tmp_path)):
        with patch("src.pl_calculator.fetch_reservations", return_value=sample_reservations):
            with TestClient(app) as client:
                resp = client.post("/api/invoices/preview", json={"month": "2026-11"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["email_sent"] is False
    assert len(data["rows"]) == 1
    assert data["rows"][0]["Guest Name"] == "Jane Doe"
    assert "expenses_enabled" in data
    assert len(data["invoices"]) == 2
    assert all(inv["url"].startswith("/files/") for inv in data["invoices"])


def test_invoices_send_requires_confirmation():
    with TestClient(app) as client:
        resp = client.post("/api/invoices/send", json={"month": "2026-11", "confirm_send": False})
    assert resp.status_code == 400


def test_invoices_send_dispatches_when_confirmed():
    with patch("src.web_app.run_monthly_pipeline", return_value=True) as mock_run:
        with TestClient(app) as client:
            resp = client.post("/api/invoices/send", json={"month": "2026-11", "confirm_send": True})
    assert resp.status_code == 200
    assert resp.json()["success"] is True
    mock_run.assert_called_once_with(target_month_override="2026-11", send_email=True)


def test_files_endpoint_blocks_path_traversal(tmp_path):
    with patch("src.web_app.OUTPUT_DIR", str(tmp_path)):
        with TestClient(app) as client:
            resp = client.get("/files/..%2F.env")
            assert resp.status_code in (400, 404)
            resp2 = client.get("/files/secret.txt")
            assert resp2.status_code in (400, 404)


def test_status_endpoint_returns_jobs_and_state():
    with TestClient(app) as client:
        resp = client.get("/api/status")
    assert resp.status_code == 200
    data = resp.json()
    assert "jobs" in data
    assert "state" in data


def test_pl_history_parses_and_sorts_csvs(tmp_path):
    feb_csv = tmp_path / "February_2026_PL.csv"
    feb_csv.write_text(
        "Reservation Code,Platform,Guest Name,Check-In,Check-Out,Nights,Total Guests,"
        "Gross Accommodation,Discounts,Adjustments,Net Accommodation Rent,"
        "Extra Guest Fee (Collected),Cleaning Fee (Collected),Gross Revenue,"
        "Platform Fee,Taxes,PM Base Fee (15% Net Acc),PM Notes Adjustment,PM Total Payout,"
        "Cleaner Base Fee,Cleaner Notes Adjustment,Cleaner Total Payout,Credit Card Fee (3%),Net Owner Income,Notes\n"
        "TOTALS,,,,,4,6,1000.00,0.00,0.00,1000.00,0.00,200.00,1200.00,50.00,0.00,150.00,0.00,150.00,200.00,0.00,200.00,10.50,789.50,\n",
        encoding="utf-8",
    )
    jan_csv = tmp_path / "January_2026_PL.csv"
    jan_csv.write_text(
        "Reservation Code,Platform,Guest Name,Check-In,Check-Out,Nights,Total Guests,"
        "Gross Accommodation,Discounts,Adjustments,Net Accommodation Rent,"
        "Extra Guest Fee (Collected),Cleaning Fee (Collected),Gross Revenue,"
        "Platform Fee,Taxes,PM Base Fee (15% Net Acc),PM Notes Adjustment,PM Total Payout,"
        "Cleaner Base Fee,Cleaner Notes Adjustment,Cleaner Total Payout,Credit Card Fee (3%),Net Owner Income,Notes\n"
        "TOTALS,,,,,2,2,500.00,0.00,0.00,500.00,0.00,150.00,650.00,25.00,0.00,75.00,0.00,75.00,150.00,0.00,150.00,6.75,393.25,\n"
        "\n"
        "PROPERTY EXPENSES (PLAID),Date,Category,Merchant / Description,Account,Amount\n"
        "TOTAL PROPERTY EXPENSES,,,,,100.00\n"
        "NET CASH FLOW (BOOKING NET - EXPENSES),,,,,293.25\n",
        encoding="utf-8",
    )
    # Non-monthly custom CSV should be ignored
    (tmp_path / "PL_Custom_2026_01_01_to_2026_01_31.csv").write_text("bad\n", encoding="utf-8")

    with patch("src.web_app.OUTPUT_DIR", str(tmp_path)):
        with TestClient(app) as client:
            resp = client.get("/api/pl/history")
    assert resp.status_code == 200
    months = resp.json()["months"]
    assert [m["month"] for m in months] == ["2026-01", "2026-02"]
    assert months[0]["label"] == "Jan 2026"
    assert months[0]["gross_revenue"] == 650.0
    assert months[0]["net_owner_income"] == 393.25
    assert months[0]["deductions"] == 256.75
    assert months[0]["property_expenses"] == 100.0
    assert months[0]["net_cash_flow"] == 293.25
    assert months[1]["label"] == "Feb 2026"
    assert months[1]["property_expenses"] is None
