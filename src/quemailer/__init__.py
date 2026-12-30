"""Official Python SDK for the QueMailer email API.

>>> from quemailer import QueMailer
>>> qm = QueMailer("qm_your_api_key")
>>> qm.send(
...     from_address={"email": "hello@yourdomain.com", "name": "Acme"},
...     to=[{"email": "janei@example.com"}],
...     subject="Welcome!",
...     html="<h1>Hello!</h1>",
... )
"""
from __future__ import annotations

__version__ = "0.1.0"

from ._client import QueMailer
from .errors import QueMailerError, ValidationErrors
from .types import (
    Address,
    AddressDict,
    Attachment,
    BatchItem,
    BatchResult,
    Email,
    EmailInput,
    ErrorType,
    MessageStatus,
    Recipient,
    SendResult,
)

__all__ = [
    "QueMailer",
    "QueMailerError",
    "ValidationErrors",
    "Address",
    "AddressDict",
    "Attachment",
    "Email",
    "EmailInput",
    "ErrorType",
    "SendResult",
    "BatchItem",
    "BatchResult",
    "Recipient",
    "MessageStatus",
    "__version__",
]
