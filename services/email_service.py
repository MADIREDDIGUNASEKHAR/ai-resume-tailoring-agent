"""
email_service.py
----------------
Sends one email per job with:
  - A plain-text body containing job title, company, and URL.
  - The tailored DOCX resume as an attachment.

Uses Gmail SMTP with an App Password (TLS on port 587).
In DRY_RUN mode the email is written to an .eml draft instead of being sent.
"""
import os
import smtplib
from datetime import datetime
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from config.settings import settings
from models.job_model import Job
from utils.helpers import ensure_dir, retry, sanitize_filename
from utils.logger import get_logger

logger = get_logger(__name__)


def _build_email_body(job: Job) -> str:
    return f"""\
Hi,

Please find attached my tailored resume for the {job.title} role at {job.company}.

Job URL: {job.url}

I am excited about the opportunity and believe my background is a strong match \
for what {job.company} is looking for. I look forward to discussing how I can \
contribute to your team.

Thanks & regards,
{settings.SENDER_NAME}
"""


def build_application_message(job: Job, resume_path: str) -> MIMEMultipart:
    """Build the MIME application email for *job* with *resume_path* attached."""
    if not os.path.exists(resume_path):
        raise FileNotFoundError(
            f"Resume file not found for attachment: {resume_path}"
        )

    subject = f"Application for {job.title} at {job.company}"
    body = _build_email_body(job)

    # ── Build MIME message ────────────────────────────────────────────────────
    msg = MIMEMultipart()
    msg["From"] = settings.EMAIL_USER or "dry-run@localhost"
    msg["To"] = settings.RECEIVER_EMAIL or "dry-run@localhost"
    msg["Subject"] = subject
    msg["Reply-To"] = settings.EMAIL_USER or "dry-run@localhost"

    msg.attach(MIMEText(body, "plain", "utf-8"))

    # ── Attach resume file ────────────────────────────────────────────────────
    attachment_name = os.path.basename(resume_path)
    with open(resume_path, "rb") as fh:
        attachment = MIMEApplication(
            fh.read(),
            _subtype="vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
    attachment.add_header(
        "Content-Disposition", "attachment", filename=attachment_name
    )
    msg.attach(attachment)
    return msg


def save_email_draft(job: Job, resume_path: str, outbox_dir: str | None = None) -> str:
    """
    DRY_RUN path: write the fully-built email to an .eml file instead of sending.
    Returns the path of the saved draft.
    """
    msg = build_application_message(job, resume_path)
    outbox = ensure_dir(outbox_dir or settings.OUTBOX_DIR)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(outbox, sanitize_filename(f"email_{job.safe_filename_part()}_{stamp}.eml"))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(msg.as_string())
    logger.info(f"[DRY_RUN] Email for job id={job.id} NOT sent; draft saved → {path}")
    return path


@retry(max_attempts=3, delay=3.0, exceptions=(smtplib.SMTPException, OSError))
def send_application_email(job: Job, resume_path: str) -> None:
    """
    Send one application email for *job* with *resume_path* attached.
    Raises on persistent failure (after retries) so the caller can log and continue.
    Refuses to send while DRY_RUN is enabled (defence in depth; the agent's
    send_email node also checks DRY_RUN and human approval).
    """
    if settings.DRY_RUN:
        raise RuntimeError("DRY_RUN is enabled; refusing to send email via SMTP.")

    msg = build_application_message(job, resume_path)
    attachment_name = os.path.basename(resume_path)

    # ── SMTP send ─────────────────────────────────────────────────────────────
    logger.info(
        f"Sending email for job id={job.id} '{job.title}' @ '{job.company}' "
        f"→ {settings.RECEIVER_EMAIL}"
    )

    with smtplib.SMTP(settings.SMTP_SERVER, settings.SMTP_PORT, timeout=30) as smtp:
        smtp.ehlo()
        smtp.starttls()
        smtp.ehlo()
        smtp.login(settings.EMAIL_USER, settings.EMAIL_PASSWORD)
        smtp.sendmail(settings.EMAIL_USER, settings.RECEIVER_EMAIL, msg.as_string())

    logger.info(
        f"Email sent successfully for job id={job.id} '{job.title}' "
        f"(attachment: {attachment_name})"
    )
