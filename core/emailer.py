"""SMTP notification support for completed reviews."""

import json
import logging
import os
import smtplib
from email.message import EmailMessage

logger = logging.getLogger(__name__)


def resolve_notification_email(installation_id: int, repository: str) -> str | None:
    try:
        mappings = json.loads(os.getenv("NOTIFICATION_EMAILS_JSON", "{}"))
    except json.JSONDecodeError:
        logger.warning("NOTIFICATION_EMAILS_JSON is invalid")
        mappings = {}
    if not isinstance(mappings, dict):
        mappings = {}
    value = mappings.get(repository) or mappings.get(str(installation_id)) or os.getenv("NOTIFICATION_EMAIL")
    return value if isinstance(value, str) and value.strip() else None


def send_review_email(recipient: str | None, repository: str, pr_number: int, comments: list[dict[str, object]], review_url: str | None) -> bool:
    if not recipient:
        logger.info("No email recipient configured for %s", repository)
        return False
    host, sender = os.getenv("SMTP_HOST"), os.getenv("SMTP_FROM")
    if not host or not sender:
        logger.warning("Email not sent: SMTP_HOST and SMTP_FROM are required")
        return False
    lines = [f"Codin-Cool found {len(comments)} recommendation(s) in {repository} PR #{pr_number}.", ""]
    for comment in comments:
        lines.extend([f"{comment['path']}:{comment['line']}", str(comment['body']), ""])
    if review_url:
        lines.extend(["Review on GitHub:", review_url])
    message = EmailMessage()
    message["Subject"] = f"Codin-Cool recommendations: {repository} PR #{pr_number}"
    message["From"], message["To"] = sender, recipient
    message.set_content("\n".join(lines))
    try:
        with smtplib.SMTP(host, int(os.getenv("SMTP_PORT", "587")), timeout=30) as smtp:
            if os.getenv("SMTP_USE_TLS", "true").lower() not in {"0", "false", "no"}:
                smtp.starttls()
            if os.getenv("SMTP_USERNAME") and os.getenv("SMTP_PASSWORD"):
                smtp.login(os.environ["SMTP_USERNAME"], os.environ["SMTP_PASSWORD"])
            smtp.send_message(message)
        return True
    except (OSError, smtplib.SMTPException) as exc:
        logger.warning("Email delivery failed: %s", exc)
        return False