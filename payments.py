import uuid
from typing import Any, Dict, Optional
from urllib.parse import urlsplit, urlunsplit

import requests

CASHFREE_SANDBOX_BASE = "https://sandbox.cashfree.com/pg"
CASHFREE_API_VERSION = "2025-01-01"
ANALYSIS_FEE_INR = 1.0
CURRENCY = "INR"
REQUEST_TIMEOUT_SECONDS = 15


class PaymentError(Exception):
    """Raised when creating or verifying a Cashfree Sandbox payment fails."""


def _headers(client_id: str, client_secret: str) -> Dict[str, str]:
    return {
        "accept": "application/json",
        "content-type": "application/json",
        "x-api-version": CASHFREE_API_VERSION,
        "x-client-id": client_id,
        "x-client-secret": client_secret,
    }


def build_return_url(base_url: str, link_id: str) -> str:
    """Attach cf_link_id query param cleanly to an HTTPS base URL."""
    parts = urlsplit(base_url.strip())
    clean_base = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    return f"{clean_base}?cf_link_id={link_id}"


def create_payment_link(
    client_id: str,
    client_secret: str,
    return_base_url: Optional[str] = None,
    amount: float = ANALYSIS_FEE_INR,
) -> Dict[str, Any]:
    """Create a Cashfree Sandbox Payment Link and return {'link_id', 'link_url', 'link_status'}."""
    if not client_id or not client_secret:
        raise PaymentError("Cashfree Sandbox credentials are missing.")

    link_id = f"crp_{uuid.uuid4().hex[:16]}"
    payload: Dict[str, Any] = {
        "link_id": link_id,
        "link_amount": amount,
        "link_currency": CURRENCY,
        "link_purpose": "Career Readiness Report Analysis (Sandbox Test)",
        "customer_details": {
            "customer_name": "Test User",
            "customer_email": "test@cashfree.com",
            "customer_phone": "9999999999",
        },
    }

    if return_base_url and return_base_url.strip().lower().startswith("https://"):
        payload["link_meta"] = {
            "return_url": build_return_url(return_base_url, link_id),
        }

    try:
        response = requests.post(
            f"{CASHFREE_SANDBOX_BASE}/links",
            json=payload,
            headers=_headers(client_id, client_secret),
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        data = response.json()
    except requests.RequestException as exc:
        raise PaymentError("Could not reach Cashfree Sandbox. Please try again.") from exc
    except ValueError as exc:
        raise PaymentError("Cashfree Sandbox returned an invalid response.") from exc

    if response.status_code not in (200, 201):
        message = data.get("message") or "Could not create Cashfree payment link."
        raise PaymentError(f"Cashfree error: {message}")

    link_url = data.get("link_url")
    if not link_url:
        raise PaymentError("Cashfree did not return a payment link URL.")

    return {
        "link_id": data.get("link_id", link_id),
        "link_url": link_url,
        "link_status": data.get("link_status", "ACTIVE"),
    }


def fetch_payment_link_status(
    client_id: str,
    client_secret: str,
    link_id: str,
) -> str:
    """Fetch and return the current link_status (e.g. 'ACTIVE', 'PAID') from Cashfree Sandbox."""
    if not client_id or not client_secret:
        raise PaymentError("Cashfree Sandbox credentials are missing.")
    if not link_id or not link_id.strip():
        raise PaymentError("Missing Cashfree payment link ID.")

    try:
        response = requests.get(
            f"{CASHFREE_SANDBOX_BASE}/links/{link_id.strip()}",
            headers=_headers(client_id, client_secret),
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        data = response.json()
    except requests.RequestException as exc:
        raise PaymentError("Could not reach Cashfree Sandbox to verify payment.") from exc
    except ValueError as exc:
        raise PaymentError("Cashfree Sandbox returned an invalid verification response.") from exc

    if response.status_code != 200:
        message = data.get("message") or "Could not verify Cashfree payment status."
        raise PaymentError(f"Cashfree verification error: {message}")

    status = data.get("link_status")
    if not status:
        raise PaymentError("Cashfree response did not include link_status.")
    return str(status).upper()
