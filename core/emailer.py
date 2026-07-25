"""Installation notification email resolution and SMTP delivery."""

import json
import logging
import os
import smtplib
from email.message import EmailMessage

logger = logging.getLogger(__name__)


def resolve_notification_email(installation_id: int, repository: str) -> str | None:
    """Resolve the configured notification address for an installation or repository."""
    mapping_raw = os.getenv("NOTIFICATION_EMAILS_JSON", "{}")
    try:
        mapping = json.loads(mapping_raw)
    except json.JSONDecodeError:
        logger.warning("NOTIFICATION_EMAILS_JSON is not valid JSON")
        mapping = {}

    if not isinstance(mapping, dict):
        logger.warning("NOTIFICATION_EMAILS_JSON must be a JSON object")
        mapping = {}

    recipient = mapping.get(repository) or mapping.get(str(installation_id))
    return recipient if isinstance(recipient, str) and recipient.strip() else os.getenv("NOTIFICATION_EMAIL")


def send_review_email(
    recipient: str | None,
    repository: str,
    pr_number: int,
    comments: list[dict[str, object]],
    review_url: str | None,
) -> bool:
    """Send the validated PR recommendations through configured SMTP."""
    if not recipient:
        logger.info("No notification email configured for %s", repository)
        return False

    host = os.getenv("SMTP_HOST")
    sender = os.getenv("SMTP_FROM")
    if not host or not sender:
        logger.warning("SMTP_HOST and SMTP_FROM are required to deliver review emails")
        return False

    lines = [
        f"Codin-Cool found {len(comments)} recommended change(s) in {repository} PR #{pr_number}.",
        "",
    ]
    for comment in comments:
        lines.extend(
            [
                f"{comment['path']}:{comment['line']}",
                str(comment["body"]),
                "",
            ]
        )
    if review_url:
        lines.extend(["Review on GitHub:", review_url])

    message = EmailMessage()
    message["Subject"] = f"Codin-Cool recommendations: {repository} PR #{pr_number}"
    message["From"] = sender
    message["To"] = recipient
    message.set_content("\n".join(lines))

    port = int(os.getenv("SMTP_PORT", "587"))
    username = os.getenv("SMTP_USERNAME")
    password = os.getenv("SMTP_PASSWORD")
    use_tls = os.getenv("SMTP_USE_TLS", "true").lower() not in {"0", "false", "no"}
    try:
        with smtplib.SMTP(host, port, timeout=30) as smtp:
            if use_tls:
                smtp.starttls()
            if username and password:
                smtp.login(username, password)
            smtp.send_message(message)
        return True
    except (OSError, smtplib.SMTPException) as exc:
        logger.warning("Unable to deliver review email for %s PR #%s: %s", repository, pr_number, exc)
        return False