import logging
import os
import re
from typing import Any

import httpx

from src.hospitable_api import load_env

logger = logging.getLogger("searetreat.plaid")

PLAID_ENV_URLS = {
    "sandbox": "https://sandbox.plaid.com",
    "development": "https://development.plaid.com",
    "production": "https://production.plaid.com",
}

CATEGORY_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("Mortgage", ("mortgage", "home loan", "mr. cooper", "pennymac", "rocket mortgage", "loancare", "cenlar", "newrez", "shellpoint")),
    ("Utilities (Port Angeles)", ("port angeles", "city of port ang", "clallam", "pud", "olympic disposal", "waste", "water", "sewer", "electric", "garbage")),
    ("Internet", ("internet", "comcast", "xfinity", "astound", "wave broadband", "ziply", "centurylink", "starlink", "t-mobile")),
    ("Insurance & Taxes", ("insurance", "property tax", "treasurer", "state farm", "allstate", "geico", "travelers", "safeco", "liberty mutual")),
    ("Supplies & Maintenance", ("home depot", "lowe's", "lowes", "amazon", "ace hardware", "true value", "plumbing", "hvac", "repair", "maintenance")),
]

EXCLUDE_NAME_KEYWORDS = (
    "melio",
    "credit card",
    "card payment",
    "autopay",
    "payment thank you",
    "chase card",
    "amex",
    "american express",
    "citi card",
    "capital one",
    "discover",
    "barclaycard",
    "first tech visa",
    "visa payment",
    "mastercard",
    "internal transfer",
    "online transfer",
    "transfer to",
    "transfer from",
)


def _plaid_base_url(env_name: str | None = None) -> str:
    env = (env_name or os.environ.get("PLAID_ENV") or "production").strip().lower()
    return PLAID_ENV_URLS.get(env, PLAID_ENV_URLS["production"])


def _get_credentials() -> tuple[str, str, str, str, str]:
    load_env()
    client_id = os.environ.get("PLAID_CLIENT_ID", "").strip()
    secret = os.environ.get("PLAID_SECRET", "").strip()
    env = (os.environ.get("PLAID_ENV") or "production").strip().lower()
    access_token = os.environ.get("PLAID_ACCESS_TOKEN", "").strip()
    account_mask = os.environ.get("PLAID_ACCOUNT_MASK", "").strip()
    return client_id, secret, env, access_token, account_mask


def _plaid_post(endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
    client_id, secret, env, _, _ = _get_credentials()
    if not client_id or not secret:
        raise ValueError("PLAID_CLIENT_ID and PLAID_SECRET must be set in .env")
    url = f"{_plaid_base_url(env)}{endpoint}"
    body = {"client_id": client_id, "secret": secret, **payload}
    with httpx.Client(timeout=30.0) as client:
        resp = client.post(url, json=body)
    data = resp.json() if resp.content else {}
    if resp.status_code >= 400:
        msg = data.get("error_message") or data.get("display_message") or f"Plaid HTTP {resp.status_code}"
        raise RuntimeError(f"Plaid API error: {msg}")
    return data


def save_access_token_to_env(access_token: str, env_path: str | None = None) -> None:
    """Persist PLAID_ACCESS_TOKEN to .env and update os.environ."""
    if env_path is None:
        root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env_path = os.path.join(root_dir, ".env")

    os.environ["PLAID_ACCESS_TOKEN"] = access_token
    lines: list[str] = []
    if os.path.exists(env_path):
        with open(env_path, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()

    updated = False
    new_lines: list[str] = []
    for line in lines:
        if re.match(r"^\s*PLAID_ACCESS_TOKEN\s*=", line):
            new_lines.append(f'PLAID_ACCESS_TOKEN="{access_token}"')
            updated = True
        else:
            new_lines.append(line)

    if not updated:
        new_lines.append(f'PLAID_ACCESS_TOKEN="{access_token}"')

    with open(env_path, "w", encoding="utf-8") as f:
        f.write("\n".join(new_lines) + "\n")


def create_link_token() -> str:
    data = _plaid_post(
        "/link/token/create",
        {
            "user": {"client_user_id": "searetreat-owner"},
            "client_name": "Sea Retreat P&L",
            "products": ["transactions"],
            "country_codes": ["US"],
            "language": "en",
        },
    )
    return data["link_token"]


def exchange_public_token(public_token: str) -> str:
    data = _plaid_post("/item/public_token/exchange", {"public_token": public_token})
    access_token = data["access_token"]
    save_access_token_to_env(access_token)
    return access_token


def get_plaid_status() -> dict[str, Any]:
    client_id, secret, env, access_token, account_mask = _get_credentials()
    configured = bool(client_id and secret)
    connected = bool(configured and access_token)
    accounts: list[dict[str, Any]] = []
    error: str | None = None

    if connected:
        try:
            data = _plaid_post("/accounts/get", {"access_token": access_token})
            for acct in data.get("accounts", []):
                mask = acct.get("mask") or ""
                if account_mask and not mask.endswith(account_mask):
                    continue
                accounts.append(
                    {
                        "account_id": acct.get("account_id"),
                        "name": acct.get("name") or acct.get("official_name") or "Account",
                        "mask": mask,
                        "type": acct.get("type") or "",
                        "subtype": acct.get("subtype") or "",
                    }
                )
        except Exception as exc:
            error = str(exc)

    return {
        "configured": configured,
        "connected": connected,
        "env": env,
        "account_mask": account_mask,
        "accounts": accounts,
        "error": error,
    }


def _classify_transaction(tx: dict[str, Any]) -> tuple[bool, str, str | None]:
    """
    Return (include, category_or_reason, exclusion_reason).
    In Plaid, positive amount = money leaving account (expense), negative = deposit/credit.
    """
    amount = float(tx.get("amount") or 0.0)
    name = (tx.get("merchant_name") or tx.get("name") or "").strip()
    name_lower = name.lower()
    pfc = tx.get("personal_finance_category") or {}
    pfc_primary = str(pfc.get("primary") or "").upper()
    pfc_detailed = str(pfc.get("detailed") or "").upper()

    if tx.get("pending"):
        return False, "", "Pending transaction"

    if amount <= 0:
        return False, "", "Deposit / credit"

    if "MORTGAGE" in pfc_detailed or any(kw in name_lower for kw in CATEGORY_RULES[0][1]):
        return True, "Mortgage", None

    if any(kw in name_lower for kw in EXCLUDE_NAME_KEYWORDS):
        return False, "", "Transfer / Credit card payoff / Melio (already accounted)"

    if pfc_primary in {"TRANSFER_OUT", "TRANSFER_IN"} or "CREDIT_CARD_PAYMENT" in pfc_detailed:
        return False, "", "Transfer / Credit card payment"

    for category, keywords in CATEGORY_RULES[1:]:
        if any(kw in name_lower for kw in keywords):
            return True, category, None

    if pfc_primary == "RENT_AND_UTILITIES":
        return True, "Utilities (Port Angeles)", None

    return True, "Other Property Expense", None


def fetch_expenses_for_range(start_date: str, end_date: str) -> dict[str, Any]:
    """Fetch and categorize checking/expense transactions from Plaid for start_date..end_date."""
    client_id, secret, _env, access_token, account_mask = _get_credentials()
    if not (client_id and secret and access_token):
        return {
            "enabled": False,
            "expenses": [],
            "excluded": [],
            "total_expenses": 0.0,
            "by_category": {},
            "error": None,
        }

    target_account_ids: list[str] | None = None
    if account_mask:
        accts_data = _plaid_post("/accounts/get", {"access_token": access_token})
        target_account_ids = [
            a["account_id"]
            for a in accts_data.get("accounts", [])
            if a.get("account_id") and str(a.get("mask") or "").endswith(account_mask)
        ]
        if not target_account_ids:
            return {
                "enabled": True,
                "expenses": [],
                "excluded": [],
                "total_expenses": 0.0,
                "by_category": {},
                "error": f"No Plaid account found ending in {account_mask}",
            }

    all_txs: list[dict[str, Any]] = []
    accounts_map: dict[str, str] = {}
    offset = 0
    total_transactions = None

    while total_transactions is None or offset < total_transactions:
        options: dict[str, Any] = {"count": 500, "offset": offset}
        if target_account_ids is not None:
            options["account_ids"] = target_account_ids
        data = _plaid_post(
            "/transactions/get",
            {
                "access_token": access_token,
                "start_date": start_date,
                "end_date": end_date,
                "options": options,
            },
        )
        for acct in data.get("accounts", []):
            acct_id = acct.get("account_id")
            if acct_id:
                mask = f" (...{acct['mask']})" if acct.get("mask") else ""
                accounts_map[acct_id] = f"{acct.get('name', 'Account')}{mask}"

        batch = data.get("transactions", [])
        all_txs.extend(batch)
        total_transactions = int(data.get("total_transactions") or len(all_txs))
        if not batch:
            break
        offset += len(batch)

    expenses: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    by_category: dict[str, float] = {}

    for tx in sorted(all_txs, key=lambda t: t.get("date") or ""):
        include, category, reason = _classify_transaction(tx)
        amount = round(float(tx.get("amount") or 0.0), 2)
        display_name = (tx.get("merchant_name") or tx.get("name") or "Unknown").strip()
        acct_name = accounts_map.get(tx.get("account_id", ""), "")

        if include:
            expenses.append(
                {
                    "date": tx.get("date") or "",
                    "name": display_name,
                    "raw_name": tx.get("name") or display_name,
                    "amount": amount,
                    "category": category,
                    "account": acct_name,
                    "transaction_id": tx.get("transaction_id") or "",
                }
            )
            by_category[category] = round(by_category.get(category, 0.0) + amount, 2)
        else:
            excluded.append(
                {
                    "date": tx.get("date") or "",
                    "name": display_name,
                    "amount": amount,
                    "reason": reason or "Excluded",
                    "account": acct_name,
                }
            )

    total_expenses = round(sum(e["amount"] for e in expenses), 2)
    return {
        "enabled": True,
        "expenses": expenses,
        "excluded": excluded,
        "total_expenses": total_expenses,
        "by_category": by_category,
        "error": None,
    }
