# Public types for the QueMailer SDK. Request shapes are TypedDicts (editor
# autocomplete on the dict forms); responses are frozen dataclasses with
# snake_case attributes.
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Literal, Optional, TypedDict, Union

from .errors import ValidationErrors

__all__ = [
    "Address",
    "AddressDict",
    "Attachment",
    "EmailInput",
    "Email",
    "SendResult",
    "BatchItem",
    "BatchResult",
    "Recipient",
    "MessageStatus",
    "ErrorType",
]

ErrorType = Literal[
    "bad_request",
    "unauthorized",
    "payment_required",
    "forbidden",
    "not_found",
    "conflict",
    "validation_error",
    "rate_limit_exceeded",
    "internal_error",
]


@dataclass(frozen=True)
class Address:
    """An email address. A bare string ("a@x.com" or "Name <a@x.com>") or a
    ``{"email": ..., "name": ...}`` dict work everywhere an Address does."""

    email: str
    name: Optional[str] = None


class _AddressDictBase(TypedDict):
    email: str


class AddressDict(_AddressDictBase, total=False):
    name: str


#: Any place an address is accepted: an :class:`Address`, a dict, or a string.
EmailInput = Union["Address", AddressDict, str]


class _AttachmentBase(TypedDict):
    type: str  # MIME type, e.g. "application/pdf"
    name: str  # file name shown to the recipient


class Attachment(_AttachmentBase, total=False):
    # base64 string, or raw bytes (the SDK encodes them for you)
    content: Union[str, bytes]
    # set to turn this into an inline image: reference it as <img src="cid:ID">
    content_id: str


# One email in a batch. Use "from" or the alias "from_address" (the latter avoids
# Python's reserved word). total=False because the server validates each item and
# returns per-item errors.
Email = TypedDict(
    "Email",
    {
        "from": EmailInput,
        "from_address": EmailInput,
        "to": Union[EmailInput, List[EmailInput]],
        "subject": str,
        "html": str,
        "text": str,
        "cc": Union[EmailInput, List[EmailInput]],
        "bcc": Union[EmailInput, List[EmailInput]],
        "reply_to": EmailInput,
        "headers": Dict[str, str],
        "attachments": List[Attachment],
    },
    total=False,
)


@dataclass(frozen=True)
class SendResult:
    """Result of :meth:`QueMailer.send`. A result means the message was accepted
    and billed, not that it was delivered."""

    message_id: str


@dataclass(frozen=True)
class BatchItem:
    """One per-email outcome in a batch, in input order."""

    status: str  # "success" | "error" | "spam"
    message_id: Optional[str] = None
    status_code: Optional[int] = None
    error_type: Optional[str] = None
    message: Optional[str] = None
    errors: ValidationErrors = field(default_factory=dict)


@dataclass(frozen=True)
class BatchResult:
    """Result of :meth:`QueMailer.batch`: one :class:`BatchItem` per input email."""

    results: List[BatchItem]


@dataclass(frozen=True)
class Recipient:
    """One recipient's current state within a :class:`MessageStatus`."""

    recipient_id: str
    address: str
    field: str  # "to" | "cc" | "bcc"
    status: str
    failure_reason: Optional[str] = None


@dataclass(frozen=True)
class MessageStatus:
    """Status of a sent message, from :meth:`QueMailer.get_message`."""

    message_id: str
    from_address: str  # the "from" field (renamed: `from` is reserved in Python)
    subject: str
    recipient_count: int
    accepted_at: str
    recipients: List[Recipient] = field(default_factory=list)
    spam_recipients: List[str] = field(default_factory=list)
