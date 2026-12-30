# QueMailer Python SDK

Official Python SDK for [QueMailer](https://quemailer.com) — a transactional email API for apps and websites.

[![PyPI](https://img.shields.io/pypi/v/quemailer.svg)](https://pypi.org/project/quemailer/)
[![Python](https://img.shields.io/pypi/pyversions/quemailer.svg)](https://pypi.org/project/quemailer/)
[![License](https://img.shields.io/pypi/l/quemailer.svg)](https://github.com/QueMailer/quemailer-python/blob/master/LICENSE)

Send the email your app depends on — password resets, receipts, notifications — through one clean API. One email or up to 100 in a single batch, with attachments, inline images and safe retries.

```bash
pip install quemailer
```

To send you need an API key and a verified sending domain from the QueMailer dashboard.

## Features

- **Send one email, or up to 100** in a single batch request
- **To, CC and BCC** with up to 50 recipients per email, plus reply-to and custom headers
- **Attachments and inline images** — pass raw `bytes` and they're base64-encoded for you; a plain-text part is generated when you send only HTML
- **Idempotent batches** — retry a timed-out batch with the same key and it never double-sends
- **Typed errors** — `QueMailerError` with the API message, field errors, and `is_validation_error` / `is_authentication_error` / `is_rate_limit_error`
- **Zero dependencies** — standard library only, fully type-hinted (`py.typed`)
- Python 3.10+

## Quick start

```python
from quemailer import QueMailer

qm = QueMailer("qm_your_api_key")

result = qm.send(
    from_address={"email": "hello@yourdomain.com", "name": "Your App"},
    to=[{"email": "user@example.com"}],
    subject="Welcome!",
    html="<h1>Hello!</h1><p>Thanks for signing up.</p>",
)

print(result.message_id)
```

Addresses accept a dict `{"email": ..., "name": ...}`, a string (`"user@example.com"` or `"Name <user@example.com>"`), or an `Address` object. A lone recipient is wrapped for you, so `to="user@example.com"` works as well as a list.

## Usage

### Send an email

```python
from quemailer import QueMailer, Address

qm = QueMailer("qm_your_api_key")

qm.send(
    from_address=Address("hello@yourdomain.com", "Your App"),
    to=[
        {"email": "user@example.com"},
        {"email": "another@example.com", "name": "John Doe"},
    ],
    subject="Hello!",
    html="<h1>Welcome</h1>",
    text="Welcome",  # optional — generated from html if omitted
)
```

### CC, BCC and reply-to

```python
qm.send(
    from_address={"email": "hello@yourdomain.com"},
    to=[{"email": "user@example.com"}],
    cc=[{"email": "cc@example.com"}],
    bcc=[{"email": "bcc@example.com"}],
    reply_to={"email": "support@yourdomain.com", "name": "Support"},
    subject="Hello",
    html="<p>Hello world</p>",
)
```

### Attachments

Pass raw `bytes` as `content` and the SDK base64-encodes it (a base64 string is accepted too):

```python
from pathlib import Path

qm.send(
    from_address={"email": "hello@yourdomain.com"},
    to=[{"email": "user@example.com"}],
    subject="Your invoice",
    html="<p>Your invoice is attached.</p>",
    attachments=[
        {
            "type": "application/pdf",
            "name": "invoice.pdf",
            "content": Path("invoice.pdf").read_bytes(),
        }
    ],
)
```

### Inline images

Give an attachment a `content_id` and reference it from the HTML with `cid:`:

```python
qm.send(
    from_address={"email": "hello@yourdomain.com"},
    to=[{"email": "user@example.com"}],
    subject="Welcome",
    html='<img src="cid:logo@yourdomain.com" alt="Logo">',
    attachments=[
        {
            "type": "image/png",
            "name": "logo.png",
            "content": Path("logo.png").read_bytes(),
            "content_id": "logo@yourdomain.com",
        }
    ],
)
```

### Batch sending

Send up to 100 emails in one request. Each is validated and billed on its own, and you get one result per email in input order — a single bad address never blocks the rest.

```python
result = qm.batch([
    {
        "from": {"email": "hello@yourdomain.com"},
        "to": [{"email": "user1@example.com"}],
        "subject": "Hello User 1",
        "html": "<p>Welcome!</p>",
    },
    {
        "from": {"email": "hello@yourdomain.com"},
        "to": [{"email": "user2@example.com"}],
        "subject": "Hello User 2",
        "html": "<p>Welcome!</p>",
    },
])

for item in result.results:
    if item.status == "success":
        print("Sent:", item.message_id)
    else:
        print("Not sent:", item.status, item.message)  # "error" or "spam"
```

Batch items use the key `"from"`, or the alias `"from_address"` if you prefer to keep one name across `send` and `batch`.

The call itself raises only on a whole-batch failure — auth, insufficient credit, a malformed body, or an empty list. Per-email problems come back inside `results`.

### Idempotent retries

Pass an `idempotency_key` to make a batch safe to retry. Create the key **once** and reuse it across retries: a repeat with the same key and body returns the original response and sends nothing again.

```python
import uuid

key = str(uuid.uuid4())

qm.batch(emails, idempotency_key=key)
# ...network blip, retry with the same key — no double send:
qm.batch(emails, idempotency_key=key)
```

Single `send()` calls are **not** deduplicated — a retried `send()` can send twice. For exactly-once delivery, use `batch()` (it may hold a single email) with a key.

### Message status

A result from `send()` means the message was accepted and billed, not that it was delivered. Poll its status:

```python
status = qm.get_message(result.message_id)

print(status.recipient_count, status.accepted_at)
for r in status.recipients:
    print(r.address, r.field, r.status, r.failure_reason or "")
```

## Configuration

```python
# API key only
qm = QueMailer("qm_your_api_key")

# with a request timeout (seconds, default 30)
qm = QueMailer("qm_your_api_key", timeout=10)
```

The API base URL is fixed to `https://api.quemailer.com`.

## Error handling

```python
from quemailer import QueMailer, QueMailerError

try:
    qm.send(...)
except QueMailerError as error:
    print(error.message)      # human-readable message
    print(error.status_code)  # HTTP status (0 = network, 408 = timeout)
    print(error.errors)       # per-field detail, {} when none
    print(error.request_id)   # quote this in a bug report

    if error.is_validation_error:      # 422
        ...
    if error.is_authentication_error:  # 401 / 403
        ...
    if error.is_rate_limit_error:      # 429 — the server sets Retry-After
        ...
```

The server enforces the rate limit and returns `429` with a `Retry-After` header; the SDK does not retry on its own. Read `error.retry_after` (seconds) to pace your retry:

```python
import time

try:
    qm.send(...)
except QueMailerError as error:
    if error.is_rate_limit_error:
        time.sleep(error.retry_after or 5)
        # ...then resend the same request
```

## Async

The client is synchronous and holds no per-request state, so it's safe to call from a thread. From async code, offload a call:

```python
import asyncio

result = await asyncio.to_thread(
    qm.send,
    from_address={"email": "hello@yourdomain.com"},
    to=[{"email": "user@example.com"}],
    subject="Hi",
    html="<p>Hi</p>",
)
```

## Limits and behaviour

| | |
|---|---|
| Base URL | `https://api.quemailer.com` (fixed) |
| API key | Passed as a Bearer token. Create it in the dashboard; it can be restricted to one sending domain |
| From address | Must use a domain you have verified in QueMailer |
| Recipients | Up to 50 per request across `to`, `cc` and `bcc` |
| Subject | Up to 998 characters |
| Attachments | Up to 10 MB per email (sum of decoded sizes) |
| Batch | Up to 100 emails per request |
| Billing | One credit per unique recipient across `to`/`cc`/`bcc`; an address repeated across fields counts once |
| Rate limit (per workspace) | 50 emails/second across every send path combined; the batch endpoint also allows up to 10 requests/second. Over either, `429` with `Retry-After: 5` |

## Requirements

- Python 3.10 or higher

## License

MIT
