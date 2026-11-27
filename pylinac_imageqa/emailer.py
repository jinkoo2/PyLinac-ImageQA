"""Email a finished analysis report to the machine's users."""

from __future__ import annotations

import html
import logging
import smtplib
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

from .cases import ImageCase
from .users import report_recipients

logger = logging.getLogger(__name__)


class ReportEmail:
    def __init__(self, sent: list[str] | None = None, reason: str = ""):
        self.sent = list(sent or [])
        self.reason = reason

    def __bool__(self) -> bool:
        return bool(self.sent)


def _message(case: ImageCase, settings: dict, pdf: Path) -> str:
    institution = html.escape(str(settings.get("Institution") or ""))
    machine = html.escape(case.device_name or case.device or "")
    phantom = html.escape(case.phantom or "")
    when = html.escape(" ".join(part for part in (case.performed_date, case.performed_time) if part))
    folder = html.escape("" if case.folder is None else str(case.folder))
    return (
        "<html><body>"
        "<p>ImageQA analysis is complete. The report is attached.</p>"
        "<table>"
        f"<tr><td>Institution</td><td>{institution or '—'}</td></tr>"
        f"<tr><td>Machine</td><td>{machine or '—'}</td></tr>"
        f"<tr><td>Phantom</td><td>{phantom or '—'}</td></tr>"
        f"<tr><td>Performed</td><td>{when or '—'}</td></tr>"
        f"<tr><td>Folder</td><td>{folder}</td></tr>"
        "</table>"
        "</body></html>"
    )


def send_message(
    settings: dict,
    recipients: list[str],
    subject: str,
    body: str,
    attachment: Path | None = None,
) -> None:
    mail = settings.get("Email") if isinstance(settings.get("Email"), dict) else {}
    from_user = str(mail.get("from_user") or "").strip()
    host = str(mail.get("host") or "").strip()
    domain = str(mail.get("domain") or "").strip().lstrip("@")
    if not from_user or not host:
        raise RuntimeError("SMTP from address and host are not set.")
    if not recipients:
        raise RuntimeError("No recipients.")
    from_addr = from_user if "@" in from_user else (f"{from_user}@{domain}" if domain else from_user)
    message = MIMEMultipart()
    message["From"] = from_addr
    message["To"] = ", ".join(recipients)
    message["Subject"] = subject
    message.attach(MIMEText(body, "html"))
    if attachment is not None and attachment.is_file():
        part = MIMEApplication(attachment.read_bytes(), _subtype="pdf")
        part.add_header("Content-Disposition", "attachment", filename="result.pdf")
        message.attach(part)
    port = int(mail.get("port") or 25)
    smtp = smtplib.SMTP(host, port, timeout=30)
    try:
        if mail.get("enable_ssl"):
            smtp.starttls()
        smtp.sendmail(from_addr, recipients, message.as_string())
    finally:
        smtp.quit()


def send_analysis_report(case: ImageCase | None, settings: dict) -> ReportEmail:
    """Send result.pdf to users who have this machine in My Machines."""
    if case is None or case.folder is None:
        return ReportEmail(reason="Case folder is not set.")
    pdf = Path(case.folder) / "result.pdf"
    if not pdf.is_file():
        return ReportEmail(reason="result.pdf was not written.")
    recipients = report_recipients(settings, case.device)
    if not recipients:
        return ReportEmail(reason="")
    mail = settings.get("Email") if isinstance(settings.get("Email"), dict) else {}
    if not str(mail.get("from_user") or "").strip() or not str(mail.get("host") or "").strip():
        return ReportEmail(reason="SMTP from address and host are not set.")
    subject = " ".join(
        part
        for part in ("ImageQA", case.device_name or case.device, case.phantom, case.performed_date)
        if part
    )
    try:
        send_message(settings, recipients, subject, _message(case, settings, pdf), pdf)
    except Exception as exc:
        logger.warning("report email failed for %s", case.folder, exc_info=True)
        return ReportEmail(reason=str(exc))
    logger.info("emailed report for %s to %s", case.folder, ", ".join(recipients))
    return ReportEmail(sent=recipients)
