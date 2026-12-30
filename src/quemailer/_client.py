# QueMailer HTTP client. Standard library only (urllib); no third-party deps.
from __future__ import annotations

import base64
import http.client
import json
import re
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Mapping, Optional, Union

from . import __version__
from .errors import QueMailerError, ValidationErrors
from .types import (
    Address,
    BatchItem,
    BatchResult,
    Email,
    EmailInput,
    MessageStatus,
    Recipient,
    SendResult,
)

#: Hardcoded API origin. The SDK talks to exactly this host.
_BASE_URL = "https://api.quemailer.com"
_USER_AGENT = f"quemailer-python/{__version__}"

_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
_ANGLE_RE = re.compile(r"<([^>]+)>")


class QueMailer:
    """Client for the QueMailer email API.

    One credit is charged per unique recipient across to/cc/bcc. Single ``send``
    calls are **not** deduplicated; for a safe retry use ``batch`` with an
    idempotency key (a batch may hold a single email).

    >>> qm = QueMailer("qm_your_api_key")
    >>> qm.send(
    ...     from_address={"email": "hello@yourdomain.com", "name": "Acme"},
    ...     to=[{"email": "jane@example.com"}],
    ...     subject="Welcome!",
    ...     html="<h1>Hello!</h1>",
    ... ).message_id
    """

    def __init__(self, api_key: str, *, timeout: float = 30.0) -> None:
        self._api_key = _clean_api_key(api_key)
        self._timeout = timeout
        # One reused TLS context, and a no-redirect opener: urllib would otherwise
        # forward the Authorization header to a redirect target on another host.
        ctx = ssl.create_default_context()
        self._opener = urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPSHandler(context=ctx))

    def __repr__(self) -> str:  # never expose the key
        return f"QueMailer(base_url={_BASE_URL!r})"

    def send(
        self,
        *,
        from_address: EmailInput,
        to: Union[EmailInput, List[EmailInput]],
        subject: str,
        html: Optional[str] = None,
        text: Optional[str] = None,
        cc: Optional[Union[EmailInput, List[EmailInput]]] = None,
        bcc: Optional[Union[EmailInput, List[EmailInput]]] = None,
        reply_to: Optional[EmailInput] = None,
        headers: Optional[Mapping[str, str]] = None,
        attachments: Optional[List[Dict[str, Any]]] = None,
    ) -> SendResult:
        """Send one message to up to 50 recipients across to/cc/bcc.

        A result means the message was accepted and billed, not delivered. Raises
        :class:`QueMailerError` on a validation, auth, credit, rate-limit, network
        or timeout failure.
        """
        _validate_single(from_address, to, subject, html, text)
        email = _normalize_email(
            {
                "from": from_address,
                "to": to,
                "subject": subject,
                "html": html,
                "text": text,
                "cc": cc,
                "bcc": bcc,
                "reply_to": reply_to,
                "headers": dict(headers) if headers is not None else None,
                "attachments": attachments,
            }
        )
        data = self._request("POST", "/v1/messages", email)
        return SendResult(message_id=str(data.get("message_id", "")))

    def batch(
        self,
        emails: List[Email],
        *,
        idempotency_key: Optional[str] = None,
    ) -> BatchResult:
        """Send 1–100 emails in one request, each validated and billed on its own.

        Returns one :class:`BatchItem` per input email, in order; inspect each
        item's ``status`` ("success" | "error" | "spam"). This call raises only on
        a whole-batch failure (auth, credit, a malformed body, an empty list) —
        per-email problems come back inside ``results``. Pass ``idempotency_key``
        to make a retry safe: a repeat with the same key and body returns the
        original response and sends nothing again.
        """
        if not emails:
            raise QueMailerError(
                "emails list is required and cannot be empty",
                422,
                {"emails": "at least one email is required"},
                "validation_error",
            )
        items = [_normalize_email(dict(e)) for e in emails]
        extra: Dict[str, str] = {}
        if idempotency_key is not None:
            _check_idempotency_key(idempotency_key)
            extra["Idempotency-Key"] = idempotency_key
        data = self._request("POST", "/v1/messages/batch", {"emails": items}, extra)
        results = data.get("results")
        rows = results if isinstance(results, list) else []
        return BatchResult(results=[_parse_batch_item(r) for r in rows])

    def get_message(self, message_id: str) -> MessageStatus:
        """Fetch the current status of a sent message.

        A result from :meth:`send` means the message was accepted and billed, not
        that it was delivered — poll this for the final per-recipient outcome.
        """
        path = "/v1/messages/" + urllib.parse.quote(str(message_id), safe="")
        return _parse_message_status(self._request("GET", path))

    # --- transport -----------------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            _BASE_URL + path,
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": _USER_AGENT,
                **(extra_headers or {}),
            },
        )
        try:
            resp = self._opener.open(req, timeout=self._timeout)
            with resp:
                return _parse_ok(resp.read())
        except urllib.error.HTTPError as e:
            # Non-2xx (including a non-followed 3xx): the error IS a response.
            raise _error_from_response(e.code, e.headers, _safe_read(e), getattr(e, "reason", None))
        except urllib.error.URLError as e:
            if isinstance(e.reason, (TimeoutError, socket.timeout)):
                raise QueMailerError("request timed out", 408) from e
            raise QueMailerError(str(e.reason), 0) from e
        except (TimeoutError, socket.timeout) as e:
            raise QueMailerError("request timed out", 408) from e
        except (OSError, http.client.HTTPException) as e:
            raise QueMailerError(str(e) or "request failed", 0) from e


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        # Never follow a redirect: urllib would resend the Authorization header
        # (bearer API key) to the new host. Surface the 3xx as an error instead.
        raise urllib.error.HTTPError(req.full_url, code, msg, headers, fp)


# --- parsing helpers ---------------------------------------------------------


def _parse_ok(raw: bytes) -> Dict[str, Any]:
    # A 2xx with an empty or non-JSON body degrades to {} rather than crashing
    # after a billed send.
    if not raw:
        return {}
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _safe_read(e: urllib.error.HTTPError) -> bytes:
    try:
        return e.read()
    except Exception:
        return b""


def _error_from_response(status: int, hdrs: Any, raw: bytes, reason: Any) -> QueMailerError:
    data: Dict[str, Any] = {}
    if raw:
        try:
            parsed = json.loads(raw.decode("utf-8", "replace"))
            if isinstance(parsed, dict):
                data = parsed
        except ValueError:
            pass
    message = data.get("message") or (str(reason) if reason else None) or "request failed"
    errors = data.get("errors") if isinstance(data.get("errors"), dict) else {}
    error_type = data.get("error_type") if isinstance(data.get("error_type"), str) else None
    request_id = hdrs.get("x-request-id") if hdrs is not None else None
    retry_after = _parse_int(hdrs.get("retry-after")) if hdrs is not None else None
    return QueMailerError(str(message), int(status), errors, error_type, request_id, retry_after)


def _parse_batch_item(r: Any) -> BatchItem:
    if not isinstance(r, dict):
        return BatchItem(status="error", message="malformed batch item")
    raw_errs = r.get("errors")
    errs: ValidationErrors = raw_errs if isinstance(raw_errs, dict) else {}
    return BatchItem(
        status=str(r.get("status", "error")),
        message_id=r.get("message_id"),
        status_code=r.get("status_code"),
        error_type=r.get("error_type"),
        message=r.get("message"),
        errors=errs,
    )


def _parse_message_status(data: Dict[str, Any]) -> MessageStatus:
    rows = data.get("recipients")
    recipients = [
        Recipient(
            recipient_id=str(r.get("recipientId", "")),
            address=str(r.get("address", "")),
            field=str(r.get("field", "")),
            status=str(r.get("status", "")),
            failure_reason=r.get("failureReason"),
        )
        for r in (rows if isinstance(rows, list) else [])
        if isinstance(r, dict)
    ]
    meta = data.get("meta")
    spam = meta.get("spam_recipients") if isinstance(meta, dict) else None
    return MessageStatus(
        message_id=str(data.get("messageId", "")),
        from_address=str(data.get("from", "")),
        subject=str(data.get("subject", "")),
        recipient_count=int(data.get("recipientCount") or 0),
        accepted_at=str(data.get("acceptedAt", "")),
        recipients=recipients,
        spam_recipients=spam if isinstance(spam, list) else [],
    )


def _parse_int(v: Any) -> Optional[int]:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


# --- payload normalization ---------------------------------------------------


def _normalize_email(d: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(d)
    if "from_address" in out and out.get("from") is None:
        out["from"] = out.pop("from_address")
    else:
        out.pop("from_address", None)
    if out.get("from") is not None:
        out["from"] = _addr(out["from"])
    for k in ("to", "cc", "bcc"):
        if out.get(k) is not None:
            out[k] = _addr_list(out[k])
    if out.get("reply_to") is not None:
        out["reply_to"] = _addr(out["reply_to"])
    if out.get("attachments") is not None:
        out["attachments"] = [_attachment(a) for a in out["attachments"]]
    return {k: v for k, v in out.items() if v is not None}


def _addr(a: Any) -> Any:
    if isinstance(a, Address):
        d: Dict[str, str] = {"email": a.email}
        if a.name is not None:
            d["name"] = a.name
        return d
    return a  # a dict or string is passed through to the API unchanged


def _addr_list(x: Any) -> List[Any]:
    # A lone address must be wrapped so a string isn't iterated character by
    # character ("a@b.com" -> ["a", "@", ...]).
    if isinstance(x, (str, dict, Address)):
        x = [x]
    return [_addr(i) for i in x]


def _attachment(a: Any) -> Any:
    if not isinstance(a, dict):
        return a
    out = dict(a)
    content = out.get("content")
    if isinstance(content, (bytes, bytearray)):
        out["content"] = base64.b64encode(bytes(content)).decode("ascii")
    return {k: v for k, v in out.items() if v is not None}


# --- validation --------------------------------------------------------------


def _validate_single(
    from_address: Any, to: Any, subject: Any, html: Any, text: Any
) -> None:
    # A lightweight check so obvious mistakes fail before a round trip. Kept no
    # stricter than the server, which does the authoritative validation.
    errors: ValidationErrors = {}
    frm = _email_of(from_address)
    if not frm:
        errors["from"] = '"from" is required'
    elif not _EMAIL_RE.match(frm):
        errors["from"] = '"from" is not a valid address'
    to_list = to if isinstance(to, (list, tuple)) else [to] if to is not None else []
    if not to_list or not any(_EMAIL_RE.match(_email_of(t)) for t in to_list):
        errors["to"] = '"to" must contain at least one valid recipient'
    if not subject:
        errors["subject"] = '"subject" is required'
    if not html and not text:
        errors["body"] = 'either "html" or "text" is required'
    if errors:
        raise QueMailerError(str(next(iter(errors.values()))), 422, errors, "validation_error")


def _email_of(a: Any) -> str:
    if a is None:
        return ""
    if isinstance(a, Address):
        return (a.email or "").strip()
    if isinstance(a, dict):
        return str(a.get("email", "")).strip()
    s = str(a)
    m = _ANGLE_RE.search(s)
    return str(m.group(1) if m else s).strip()


def _clean_api_key(key: Any) -> str:
    # Reject control / non-ASCII bytes here: otherwise http.client raises a
    # ValueError on send whose text contains the key.
    if not isinstance(key, str) or not key.strip():
        raise QueMailerError("API key is required", 401)
    cleaned = key.strip()
    if any(ord(c) < 0x21 or ord(c) > 0x7E for c in cleaned):
        raise QueMailerError("API key contains invalid characters", 401)
    return cleaned


def _check_idempotency_key(key: Any) -> None:
    if not isinstance(key, str) or not (1 <= len(key) <= 255) or any(
        ord(c) < 0x21 or ord(c) > 0x7E for c in key
    ):
        errs: ValidationErrors = {
            "idempotency_key": "must be 1-255 printable ASCII characters without spaces"
        }
        raise QueMailerError(
            "idempotency key must be 1-255 printable ASCII characters without spaces",
            422,
            errs,
            "validation_error",
        )
