"""wallet_transfer_signed must report what the node actually said.

The RustChain node's POST /wallet/transfer/signed answers an accepted transfer
with ``{"ok": true, "phase": "pending", "pending_id", "tx_hash",
"confirms_at", ...}`` and a rejection with an HTTP 4xx and ``{"error": ...}``.
Earlier releases read ``transaction_id``/``new_balance`` (fields the node never
sends), so an accepted transfer came back as ``success: True`` with
``transaction_id: None``, and a rejection surfaced only as a bare
``HTTPStatusError`` with the node's reason discarded.
"""

import shutil
import tempfile
from pathlib import Path
from unittest import mock

import httpx
import pytest

from rustchain_mcp import rustchain_crypto, server

NODE = "https://rustchain.test"
TO = "RTC" + "c" * 40


def _raw(tool):
    return getattr(tool, "fn", tool)


@pytest.fixture
def sender():
    temp_dir = tempfile.mkdtemp()
    with mock.patch.object(rustchain_crypto.Path, "home", return_value=Path(temp_dir)):
        rustchain_crypto.create_wallet("result-sender", password="pw-result")
        yield "result-sender"
    shutil.rmtree(temp_dir, ignore_errors=True)


def _transfer(handler):
    """Run wallet_transfer_signed against an httpx.MockTransport node."""
    client = httpx.Client(transport=httpx.MockTransport(handler))
    with (
        mock.patch.object(server, "RUSTCHAIN_NODE", NODE),
        mock.patch.object(server, "get_client", return_value=client),
        mock.patch.object(
            server, "rustchain_transfer_signed", _raw(server.rustchain_transfer_signed)
        ),
    ):
        return _raw(server.wallet_transfer_signed)(
            from_wallet_id="result-sender",
            to_address=TO,
            amount_rtc=2.0,
            password="pw-result",
            memo="m",
            confirm=True,
        )


def test_accepted_transfer_surfaces_tx_hash_and_pending_phase(sender):
    def handler(request):
        return httpx.Response(200, json={
            "ok": True, "verified": True, "phase": "pending", "pending_id": 42,
            "tx_hash": "ab" * 16, "confirms_at": 1790000000,
            "message": "Transfer pending. Will confirm in 24 hours unless voided.",
        })

    result = _transfer(handler)

    assert result["success"] is True
    assert result["tx_hash"] == "ab" * 16
    assert result["transaction_id"] == "ab" * 16
    assert result["pending_id"] == 42
    assert result["phase"] == "pending"
    assert result["confirms_at"] == 1790000000


def test_rejected_transfer_is_not_success_and_keeps_node_reason(sender):
    def handler(request):
        return httpx.Response(400, json={"error": "Insufficient available balance"})

    result = _transfer(handler)

    assert result["success"] is False
    assert result["ok"] is False
    assert result["code"] == "TRANSFER_REJECTED"
    assert result["status_code"] == 400
    assert result["error"] == "Insufficient available balance"


def test_bad_signature_401_is_reported_not_raised(sender):
    def handler(request):
        return httpx.Response(401, json={"error": "Invalid signature"})

    result = _transfer(handler)

    assert result["success"] is False
    assert result["error"] == "Invalid signature"


def test_200_without_ok_true_is_not_success(sender):
    def handler(request):
        return httpx.Response(200, json={"ok": False, "error": "nonce replay"})

    result = _transfer(handler)

    assert result["success"] is False
    assert result["error"] == "nonce replay"


def test_read_timeout_is_flagged_outcome_unknown(sender):
    def handler(request):
        raise httpx.ReadTimeout("timed out", request=request)

    result = _transfer(handler)

    assert result["success"] is False
    assert result["code"] == "TRANSFER_OUTCOME_UNKNOWN"
    assert result["outcome_unknown"] is True
    assert "wallet_history" in result["error"]


def test_connect_error_is_known_not_submitted(sender):
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    result = _transfer(handler)

    assert result["success"] is False
    assert result["code"] == "NODE_UNREACHABLE"
    assert result["outcome_unknown"] is False


# --- Review fixes (codex / grok / astra) -------------------------------------


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_5xx_is_outcome_unknown_not_a_retryable_rejection(sender, status):
    # The node commits the pending row before writing its response and sits
    # behind nginx/gunicorn, so a 5xx can arrive after the transfer was queued.
    def handler(request):
        return httpx.Response(status, text="Bad Gateway")

    result = _transfer(handler)

    assert result["success"] is False
    assert result["code"] == "TRANSFER_OUTCOME_UNKNOWN"
    assert result["outcome_unknown"] is True
    assert result["retryable"] is False
    assert result["status_code"] == status
    assert "wallet_history" in result["error"]


def test_4xx_rejection_is_definite_and_not_retryable(sender):
    def handler(request):
        return httpx.Response(400, json={"error": "Insufficient available balance"})

    result = _transfer(handler)

    assert result["outcome_unknown"] is False
    assert result["retryable"] is False


def test_2xx_without_boolean_ok_is_invalid_response_outcome_unknown(sender):
    # e.g. a node schema change that drops "ok" but still queues the transfer.
    def handler(request):
        return httpx.Response(200, json={"phase": "pending", "tx_hash": "abc"})

    result = _transfer(handler)

    assert result["success"] is False
    assert result["code"] == "INVALID_NODE_RESPONSE"
    assert result["outcome_unknown"] is True
    assert result["retryable"] is False
    assert result["node_response"] == {"phase": "pending", "tx_hash": "abc"}


def test_2xx_ok_string_is_not_treated_as_boolean(sender):
    def handler(request):
        return httpx.Response(200, json={"ok": "true", "tx_hash": "abc"})

    result = _transfer(handler)

    assert result["success"] is False
    assert result["code"] == "INVALID_NODE_RESPONSE"
    assert result["outcome_unknown"] is True


def test_2xx_explicit_ok_false_is_definite_rejection(sender):
    def handler(request):
        return httpx.Response(200, json={"ok": False, "error": "nonce replay"})

    result = _transfer(handler)

    assert result["code"] == "TRANSFER_REJECTED"
    assert result["outcome_unknown"] is False


@pytest.mark.parametrize("exc_type", [httpx.ConnectTimeout, httpx.PoolTimeout])
def test_connect_and_pool_timeouts_mean_nothing_was_sent(sender, exc_type):
    # Neither is a ConnectError subclass, but no request bytes were sent.
    def handler(request):
        raise exc_type("timed out", request=request)

    result = _transfer(handler)

    assert result["success"] is False
    assert result["code"] == "NODE_UNREACHABLE"
    assert result["outcome_unknown"] is False


def test_wrong_password_result_has_success_key(sender):
    # The README example branches on result["success"]; a local failure used
    # to return {error, hint} only, so that raised KeyError.
    client = httpx.Client(transport=httpx.MockTransport(
        lambda request: pytest.fail("nothing may be sent for a wrong password")
    ))
    with mock.patch.object(server, "get_client", return_value=client):
        result = _raw(server.wallet_transfer_signed)(
            from_wallet_id="result-sender",
            to_address=TO,
            amount_rtc=2.0,
            password="wrong-password",
            confirm=True,
        )

    assert result["success"] is False
    assert result["ok"] is False
    assert result["outcome_unknown"] is False
    assert "not found or incorrect password" in result["error"]


# --- Transfer authorization and input validation (issue #318) ----------------


def _transfer_expecting_nothing_sent(**kwargs):
    """Run wallet_transfer_signed with mocks that fail if anything is signed
    or submitted, and return the tool result."""
    client = httpx.Client(transport=httpx.MockTransport(
        lambda request: pytest.fail("nothing may be sent for a rejected transfer")
    ))
    with (
        mock.patch.object(server, "get_client", return_value=client),
        mock.patch.object(
            server.rustchain_crypto, "sign_message",
            side_effect=AssertionError("nothing may be signed for a rejected transfer"),
        ) as sign_mock,
    ):
        args = {
            "from_wallet_id": "result-sender",
            "to_address": TO,
            "amount_rtc": 2.0,
            "password": "pw-result",
        }
        args.update(kwargs)
        result = _raw(server.wallet_transfer_signed)(**args)
    return result, sign_mock


def test_confirm_false_signs_and_submits_nothing(sender):
    result, sign_mock = _transfer_expecting_nothing_sent()

    assert result["success"] is False
    assert result["ok"] is False
    assert result["code"] == "CONFIRMATION_REQUIRED"
    # The would-be transfer is echoed so the caller can present it for review
    assert result["from_wallet_id"] == "result-sender"
    assert result["to_address"] == TO
    assert result["amount_rtc"] == 2.0
    assert "irreversible" in result["message"]
    assert "explicit human instruction" in result["message"]
    sign_mock.assert_not_called()


def test_empty_password_fails_closed(sender):
    result, sign_mock = _transfer_expecting_nothing_sent(password="", confirm=True)

    assert result["success"] is False
    assert result["ok"] is False
    assert result["code"] == "PASSWORD_REQUIRED"
    assert "seed phrase" in result["hint"]
    sign_mock.assert_not_called()


@pytest.mark.parametrize("bad_amount", [-1, 0, float("nan"), float("inf"), float("-inf")])
def test_invalid_amount_rejected_before_signing(sender, bad_amount):
    result, sign_mock = _transfer_expecting_nothing_sent(
        amount_rtc=bad_amount, confirm=True
    )

    assert result["success"] is False
    assert result["ok"] is False
    assert result["code"] == "INVALID_AMOUNT"
    assert result["outcome_unknown"] is False
    sign_mock.assert_not_called()


@pytest.mark.parametrize("bad_address", [
    "RTCrecipient0000",      # too short
    "RTC" + "c" * 39,        # one char short
    "RTC" + "g" * 40,        # non-hex
    "rtc" + "c" * 40,        # wrong prefix case
    "0x" + "c" * 40,         # not an RTC address
    "",
])
def test_invalid_address_rejected_before_signing(sender, bad_address):
    result, sign_mock = _transfer_expecting_nothing_sent(
        to_address=bad_address, confirm=True
    )

    assert result["success"] is False
    assert result["ok"] is False
    assert result["code"] == "INVALID_ADDRESS"
    assert result["outcome_unknown"] is False
    sign_mock.assert_not_called()
