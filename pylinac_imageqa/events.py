"""Send selected app events by email and by a chat webhook."""

from __future__ import annotations

import html
import json
import logging
import socket
import time
import urllib.error
import urllib.request

from .emailer import send_message
from .users import looks_like_email

logger = logging.getLogger(__name__)

EVENT_ERROR = "error"
EVENT_SERVICE_START = "service_start"
EVENT_SERVICE_STOP = "service_stop"
EVENT_SERVICE_CRASH = "service_crash"

_EVENT_TITLES = {
    EVENT_ERROR: "Error",
    EVENT_SERVICE_START: "Service started",
    EVENT_SERVICE_STOP: "Service stopped",
    EVENT_SERVICE_CRASH: "Service crashed",
}
_ERROR_REPEAT_SEC = 60.0
_recent_errors: dict[str, float] = {}


def event_addresses(settings: dict) -> list[str]:
    block = settings.get("Events") if isinstance(settings.get("Events"), dict) else {}
    found: list[str] = []
    seen: set[str] = set()
    for part in str(block.get("email") or "").replace(";", ",").split(","):
        address = part.strip()
        key = address.casefold()
        if not looks_like_email(address) or key in seen:
            continue
        seen.add(key)
        found.append(address)
    return found


def notify_event(settings: dict | None, event: str, summary: str, detail: str = "") -> None:
    """Send one app event when that event is turned on. Failures are only logged."""
    block = (settings or {}).get("Events") if isinstance((settings or {}).get("Events"), dict) else {}
    if not block or not block.get(event):
        return
    title = _EVENT_TITLES.get(event, event)
    text = _event_text(title, summary, detail)
    if event == EVENT_ERROR and _repeated(text):
        logger.info("skipped repeated error notification")
        return
    addresses = event_addresses(settings or {})
    if addresses:
        _send_email(settings or {}, addresses, title, text)
    url = str(block.get("webhook_url") or "").strip()
    if url:
        _post_webhook(url, text)


def _repeated(text: str) -> bool:
    now = time.monotonic()
    previous = _recent_errors.get(text)
    _recent_errors[text] = now
    return previous is not None and now - previous < _ERROR_REPEAT_SEC


def _event_text(title: str, summary: str, detail: str) -> str:
    from . import __version__

    host = socket.gethostname() or "this computer"
    lines = [f"ImageQA {__version__} on {host}", title]
    summary = str(summary or "").strip()
    detail = str(detail or "").strip()
    if summary and summary != title:
        lines.append(summary)
    if detail:
        lines.append(detail)
    return "\n".join(lines)[:3500]


def _send_email(settings: dict, addresses: list[str], title: str, text: str) -> None:
    mail = settings.get("Email") if isinstance(settings.get("Email"), dict) else {}
    if not str(mail.get("from_user") or "").strip() or not str(mail.get("host") or "").strip():
        logger.info("event email skipped: SMTP from address and host are not set")
        return
    body = "<html><body><pre>" + html.escape(text) + "</pre></body></html>"
    try:
        send_message(settings, addresses, f"ImageQA {title}", body)
    except Exception:
        logger.exception("event email failed")
        return
    logger.info("emailed %s to %s", title, ", ".join(addresses))


def _post_webhook(url: str, text: str) -> None:
    if not url.lower().startswith(("https://", "http://")):
        logger.info("event webhook skipped: URL must start with http:// or https://")
        return
    payload = json.dumps({"text": text}).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            response.read()
    except (OSError, urllib.error.URLError):
        logger.exception("event webhook failed")
        return
    logger.info("posted event to webhook")
