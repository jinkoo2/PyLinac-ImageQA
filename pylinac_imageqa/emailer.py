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


def _unknown_message(series: dict, settings: dict, device_name: str, analyzed_as: str) -> str:
    kind = "3D" if int(series.get("dim") or 2) == 3 else "2D"
    files = series.get("files") or []
    rows = (
        ("Institution", str(settings.get("Institution") or "")),
        ("Machine", device_name),
        ("Kind", kind),
        ("Patient", str(series.get("patient") or "")),
        ("Date", str(series.get("date") or "")),
        ("Time", str(series.get("time") or "")),
        ("Description", str(series.get("description") or "")),
        ("Modality", str(series.get("modality") or "")),
        ("Plan", str(series.get("plan_name") or "")),
        ("Beam", str(series.get("beam_name") or "")),
        ("Beam number", str(series.get("beam_number") or "")),
        ("Station", str(series.get("station") or "")),
        ("Files", str(len(files))),
        ("Folder", str(series.get("source_folder") or "")),
    )
    detail = "".join(
        f"<tr><td>{html.escape(label)}</td><td>{html.escape(value) or '—'}</td></tr>" for label, value in rows
    )
    if analyzed_as:
        outcome = (
            f"Automatic analysis will use {html.escape(analyzed_as)} "
            "because the image description matched that phantom."
        )
    else:
        outcome = (
            "The image was not imported. Choose its phantom in Import DICOM Images "
            "so the next acquisition of this setup is recognized."
        )
    return (
        "<html><body>"
        "<p>This image has no saved phantom in phantom_selections.json.</p>"
        f"<p>{outcome}</p>"
        f"<table>{detail}</table>"
        "</body></html>"
    )


def send_unknown_image(series: dict, settings: dict, device: str, device_name: str, analyzed_as: str = "") -> ReportEmail:
    """Tell the machine's users that this image is not in phantom_selections.json."""
    recipients = report_recipients(settings, device)
    if not recipients:
        return ReportEmail(reason="No users have this machine under My Machines.")
    mail = settings.get("Email") if isinstance(settings.get("Email"), dict) else {}
    if not str(mail.get("from_user") or "").strip() or not str(mail.get("host") or "").strip():
        return ReportEmail(reason="SMTP from address and host are not set.")
    when = str(series.get("date") or "")
    kind = "3D" if int(series.get("dim") or 2) == 3 else "2D"
    subject = " ".join(part for part in ("ImageQA", "unknown", kind, "image", device_name, when) if part)
    try:
        send_message(
            settings,
            recipients,
            subject,
            _unknown_message(series, settings, device_name, analyzed_as),
        )
    except Exception as exc:
        logger.warning("unknown-image email failed", exc_info=True)
        return ReportEmail(reason=str(exc))
    logger.info("emailed unknown image to %s", ", ".join(recipients))
    return ReportEmail(sent=recipients)


def send_processing_error(
    settings: dict,
    device: str,
    device_name: str,
    message: str,
    *,
    phantom: str = "",
    when: str = "",
    folder: str = "",
    source: str = "",
) -> ReportEmail:
    """Tell the machine's users that automatic processing failed."""
    recipients = report_recipients(settings, device)
    if not recipients:
        return ReportEmail(reason="No users have this machine under My Machines.")
    mail = settings.get("Email") if isinstance(settings.get("Email"), dict) else {}
    if not str(mail.get("from_user") or "").strip() or not str(mail.get("host") or "").strip():
        return ReportEmail(reason="SMTP from address and host are not set.")
    subject = " ".join(part for part in ("ImageQA", "error", device_name, phantom, when) if part)
    rows = (
        ("Machine", device_name),
        ("Phantom", phantom),
        ("Date", when),
        ("Case folder", folder),
        ("Source folder", source),
    )
    detail = "".join(
        f"<tr><td>{html.escape(label)}</td><td>{html.escape(value) or '—'}</td></tr>" for label, value in rows
    )
    body = (
        "<html><body>"
        "<p>Automatic processing failed.</p>"
        f"<p>{html.escape(message)}</p>"
        f"<table>{detail}</table>"
        "</body></html>"
    )
    try:
        send_message(settings, recipients, subject, body)
    except Exception as exc:
        logger.warning("processing-error email failed", exc_info=True)
        return ReportEmail(reason=str(exc))
    logger.info("emailed processing error to %s", ", ".join(recipients))
    return ReportEmail(sent=recipients)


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
