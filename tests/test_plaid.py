from unittest.mock import patch

from fastapi.testclient import TestClient

from src.plaid_client import _classify_transaction, fetch_expenses_for_range, save_access_token_to_env
from src.web_app import app


def test_classify_transactions_excludes_melio_and_cc_payoff():
    # Mortgage should be included as Mortgage
    inc, cat, _ = _classify_transaction({"amount": 2400.00, "name": "FIRST TECH MORTGAGE", "pending": False})
    assert inc is True
    assert cat == "Mortgage"

    # Port Angeles utilities should be included
    inc, cat, _ = _classify_transaction({"amount": 215.40, "name": "CITY OF PORT ANGELES UTIL", "pending": False})
    assert inc is True
    assert cat == "Utilities (Port Angeles)"

    # Internet should be included
    inc, cat, _ = _classify_transaction({"amount": 85.00, "name": "ASTOUND BROADBAND INTERNET", "pending": False})
    assert inc is True
    assert cat == "Internet"

    # Melio & Credit Card payoff should be excluded to avoid double-counting
    inc, _, reason = _classify_transaction({"amount": 600.00, "name": "MELIO PAYMENTS", "pending": False})
    assert inc is False
    assert "Melio" in reason

    inc, _, reason = _classify_transaction({"amount": 1200.00, "name": "CHASE CREDIT CARD AUTOPAY", "pending": False})
    assert inc is False
    assert "Credit card" in reason

    # Incoming deposit (negative in Plaid) should be excluded
    inc, _, _ = _classify_transaction({"amount": -1500.00, "name": "HOSPITABLE PAYOUT", "pending": False})
    assert inc is False


def test_save_access_token_to_env_preserves_existing(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text('HOSPITABLE_PAT="abc"\nPLAID_ACCESS_TOKEN=""\n', encoding="utf-8")
    save_access_token_to_env("access-prod-123", env_path=str(env_file))
    content = env_file.read_text(encoding="utf-8")
    assert 'HOSPITABLE_PAT="abc"' in content
    assert 'PLAID_ACCESS_TOKEN="access-prod-123"' in content


def test_fetch_expenses_for_range_aggregates_and_excludes():
    mock_plaid_response = {
        "accounts": [{"account_id": "acc1", "name": "First Tech Checking", "mask": "1234"}],
        "transactions": [
            {"transaction_id": "t1", "account_id": "acc1", "date": "2026-11-01", "name": "First Tech Mortgage", "amount": 2200.00, "pending": False},
            {"transaction_id": "t2", "account_id": "acc1", "date": "2026-11-10", "name": "City of Port Angeles", "amount": 180.50, "pending": False},
            {"transaction_id": "t3", "account_id": "acc1", "date": "2026-11-15", "name": "Melio Gigi PM", "amount": 387.87, "pending": False},
            {"transaction_id": "t4", "account_id": "acc1", "date": "2026-11-28", "name": "Chase Credit Card Payment", "amount": 1105.06, "pending": False},
        ],
        "total_transactions": 4,
    }
    with patch("src.plaid_client._get_credentials", return_value=("cid", "sec", "production", "tok", "")):
        with patch("src.plaid_client._plaid_post", return_value=mock_plaid_response):
            res = fetch_expenses_for_range("2026-11-01", "2026-11-30")

    assert res["enabled"] is True
    assert res["total_expenses"] == 2380.50
    assert len(res["expenses"]) == 2
    assert len(res["excluded"]) == 2


def test_fetch_expenses_filters_by_account_mask():
    accounts_resp = {
        "accounts": [
            {"account_id": "acc_other", "name": "Savings", "mask": "9999"},
            {"account_id": "acc_202", "name": "Checking", "mask": "0202"},
        ]
    }
    tx_resp = {
        "accounts": accounts_resp["accounts"],
        "transactions": [
            {"transaction_id": "t1", "account_id": "acc_202", "date": "2026-11-01", "name": "First Tech Mortgage", "amount": 2200.00, "pending": False},
        ],
        "total_transactions": 1,
    }
    calls = []

    def fake_post(endpoint, payload):
        calls.append((endpoint, payload))
        if endpoint == "/accounts/get":
            return accounts_resp
        return tx_resp

    with patch("src.plaid_client._get_credentials", return_value=("cid", "sec", "production", "tok", "202")):
        with patch("src.plaid_client._plaid_post", side_effect=fake_post):
            res = fetch_expenses_for_range("2026-11-01", "2026-11-30")

    assert res["total_expenses"] == 2200.00
    assert calls[1][1]["options"]["account_ids"] == ["acc_202"]


def test_plaid_status_and_link_token_endpoints():
    with patch("src.web_app.get_plaid_status", return_value={"configured": True, "connected": False, "env": "production", "accounts": [], "error": None}):
        with TestClient(app) as client:
            resp = client.get("/api/plaid/status")
            assert resp.status_code == 200
            assert resp.json()["configured"] is True

    with patch("src.web_app.create_link_token", return_value="link-prod-xyz"):
        with TestClient(app) as client:
            resp = client.post("/api/plaid/link-token")
            assert resp.status_code == 200
            assert resp.json()["link_token"] == "link-prod-xyz"
