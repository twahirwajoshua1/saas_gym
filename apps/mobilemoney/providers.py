"""
Talking to MTN MoMo and Airtel Money. Nothing else in the project calls them.

Both follow the same three steps: get a short-lived token with the gym's keys,
ask the member's phone to pay ("request to pay"), and ask later whether it was
paid. Whatever the provider answers is mapped to WAITING, PAID or FAILED here,
so the rest of the code never reads provider-specific words.

MTN MoMo Open API (Collection):
    POST {base}/collection/token/                  Basic api_user:api_key
    POST {base}/collection/v1_0/requesttopay       202 Accepted
    GET  {base}/collection/v1_0/requesttopay/{id}  status PENDING|SUCCESSFUL|FAILED

Airtel Africa Open API (Collection):
    POST {base}/auth/oauth2/token                  client_credentials
    POST {base}/merchant/v1/payments/              X-Country RW, X-Currency RWF
    GET  {base}/standard/v1/payments/{id}          status TS (paid), TF (failed), else waiting

Tests replace `send` so no real request leaves the machine.
"""

import base64
from dataclasses import dataclass

import requests

TIMEOUT_SECONDS = 20
WAITING, PAID, FAILED = "waiting", "paid", "failed"


class ProviderError(Exception):
    """The provider could not be reached, or refused. The message is safe to show staff."""


@dataclass(frozen=True)
class Keys:
    base_url: str
    username: str  # MTN API user, or Airtel client ID
    secret: str  # MTN API key, or Airtel client secret
    subscription_key: str = ""  # MTN only
    target_environment: str = ""  # MTN only


@dataclass(frozen=True)
class Answer:
    status: str  # WAITING, PAID or FAILED
    provider_reference: str = ""
    reason: str = ""


def send(method: str, url: str, **kwargs) -> requests.Response:
    """The one place a request leaves for a provider."""
    try:
        return requests.request(method, url, timeout=TIMEOUT_SECONDS, **kwargs)
    except requests.RequestException as error:
        raise ProviderError(f"Could not reach the provider ({error.__class__.__name__}).") from None


def _json(response) -> dict:
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _url(keys: Keys, path: str) -> str:
    return keys.base_url.rstrip("/") + path


# --- MTN MoMo ----------------------------------------------------------------


def _mtn_token(keys: Keys) -> str:
    basic = base64.b64encode(f"{keys.username}:{keys.secret}".encode()).decode()
    response = send(
        "POST",
        _url(keys, "/collection/token/"),
        headers={
            "Authorization": f"Basic {basic}",
            "Ocp-Apim-Subscription-Key": keys.subscription_key,
        },
    )
    token = _json(response).get("access_token")
    if response.status_code != 200 or not token:
        raise ProviderError(f"MTN refused the keys (answer {response.status_code}).")
    return token


def _mtn_headers(keys: Keys, token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "X-Target-Environment": keys.target_environment,
        "Ocp-Apim-Subscription-Key": keys.subscription_key,
        "Content-Type": "application/json",
    }


def mtn_request(keys: Keys, *, reference: str, phone: str, amount: int, note: str, callback: str):
    token = _mtn_token(keys)
    headers = {**_mtn_headers(keys, token), "X-Reference-Id": reference}
    if callback:
        headers["X-Callback-Url"] = callback
    response = send(
        "POST",
        _url(keys, "/collection/v1_0/requesttopay"),
        headers=headers,
        json={
            "amount": str(amount),
            "currency": "RWF" if keys.target_environment != "sandbox" else "EUR",
            "externalId": reference,
            "payer": {"partyIdType": "MSISDN", "partyId": phone.lstrip("+")},
            "payerMessage": note[:150],
            "payeeNote": note[:150],
        },
    )
    if response.status_code != 202:
        raise ProviderError(f"MTN did not accept the request (answer {response.status_code}).")


def mtn_status(keys: Keys, *, reference: str) -> Answer:
    token = _mtn_token(keys)
    response = send(
        "GET",
        _url(keys, f"/collection/v1_0/requesttopay/{reference}"),
        headers=_mtn_headers(keys, token),
    )
    if response.status_code == 404:
        return Answer(FAILED, reason="MTN does not know this request.")
    if response.status_code != 200:
        raise ProviderError(f"MTN did not answer the check (answer {response.status_code}).")
    data = _json(response)
    status = str(data.get("status", "")).upper()
    if status == "SUCCESSFUL":
        return Answer(PAID, str(data.get("financialTransactionId", ""))[:80])
    if status in ("FAILED", "REJECTED", "TIMEOUT", "EXPIRED"):
        return Answer(FAILED, reason=str(data.get("reason", status))[:200])
    return Answer(WAITING)


# --- Airtel Money ---------------------------------------------------------------


def _airtel_token(keys: Keys) -> str:
    response = send(
        "POST",
        _url(keys, "/auth/oauth2/token"),
        headers={"Content-Type": "application/json", "Accept": "*/*"},
        json={
            "client_id": keys.username,
            "client_secret": keys.secret,
            "grant_type": "client_credentials",
        },
    )
    token = _json(response).get("access_token")
    if response.status_code != 200 or not token:
        raise ProviderError(f"Airtel refused the keys (answer {response.status_code}).")
    return token


def _airtel_headers(token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "X-Country": "RW",
        "X-Currency": "RWF",
        "Content-Type": "application/json",
        "Accept": "*/*",
    }


def _local_number(phone: str) -> str:
    """Airtel wants the number without the country code: +250731234567 -> 731234567."""
    digits = "".join(ch for ch in phone if ch.isdigit())
    return digits[3:] if digits.startswith("250") else digits.lstrip("0")


def airtel_request(
    keys: Keys, *, reference: str, phone: str, amount: int, note: str, callback: str
):
    token = _airtel_token(keys)
    response = send(
        "POST",
        _url(keys, "/merchant/v1/payments/"),
        headers=_airtel_headers(token),
        json={
            "reference": note[:64],
            "subscriber": {"country": "RW", "currency": "RWF", "msisdn": _local_number(phone)},
            "transaction": {"amount": amount, "country": "RW", "currency": "RWF", "id": reference},
        },
    )
    data = _json(response)
    ok = (data.get("status") or {}).get("success")
    if response.status_code != 200 or ok is False:
        raise ProviderError(f"Airtel did not accept the request (answer {response.status_code}).")


def airtel_status(keys: Keys, *, reference: str) -> Answer:
    token = _airtel_token(keys)
    response = send(
        "GET", _url(keys, f"/standard/v1/payments/{reference}"), headers=_airtel_headers(token)
    )
    if response.status_code != 200:
        raise ProviderError(f"Airtel did not answer the check (answer {response.status_code}).")
    transaction = ((_json(response).get("data") or {}).get("transaction")) or {}
    status = str(transaction.get("status", "")).upper()
    if status == "TS":
        return Answer(PAID, str(transaction.get("airtel_money_id", ""))[:80])
    if status == "TF":
        return Answer(FAILED, reason=str(transaction.get("message", "Not paid"))[:200])
    return Answer(WAITING)


# --- One door for both ----------------------------------------------------------


def test_keys(provider: str, keys: Keys) -> None:
    """Raises ProviderError unless the provider gives a token for these keys."""
    (_mtn_token if provider == "mtn" else _airtel_token)(keys)


def request_to_pay(provider: str, keys: Keys, **details) -> None:
    (mtn_request if provider == "mtn" else airtel_request)(keys, **details)


def status_of(provider: str, keys: Keys, *, reference: str) -> Answer:
    return (mtn_status if provider == "mtn" else airtel_status)(keys, reference=reference)
