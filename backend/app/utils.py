import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import emails  # type: ignore
from jinja2 import Template

from app.core.config import settings
from app.models import RunStatus

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@dataclass
class EmailData:
    html_content: str
    subject: str


def render_email_template(*, template_name: str, context: dict[str, Any]) -> str:
    template_str = (
        Path(__file__).parent / "email-templates" / "build" / template_name
    ).read_text()
    html_content = Template(template_str).render(context)
    return html_content


def send_email(
    *,
    email_to: str,
    subject: str = "",
    html_content: str = "",
) -> None:
    assert settings.emails_enabled, "no provided configuration for email variables"
    message = emails.Message(
        subject=subject,
        html=html_content,
        mail_from=(settings.EMAILS_FROM_NAME, settings.EMAILS_FROM_EMAIL),
    )
    smtp_options = {"host": settings.SMTP_HOST, "port": settings.SMTP_PORT}
    if settings.SMTP_TLS:
        smtp_options["tls"] = True
    elif settings.SMTP_SSL:
        smtp_options["ssl"] = True
    if settings.SMTP_USER:
        smtp_options["user"] = settings.SMTP_USER
    if settings.SMTP_PASSWORD:
        smtp_options["password"] = settings.SMTP_PASSWORD
    response = message.send(to=email_to, smtp=smtp_options)
    logger.info(f"send email result: {response}")


def generate_test_email(email_to: str) -> EmailData:
    project_name = settings.PROJECT_NAME
    subject = f"{project_name} - Test email"
    html_content = render_email_template(
        template_name="test_email.html",
        context={"project_name": settings.PROJECT_NAME, "email": email_to},
    )
    return EmailData(html_content=html_content, subject=subject)


def generate_reset_password_email(email_to: str, email: str, token: str) -> EmailData:
    project_name = settings.PROJECT_NAME
    subject = f"{project_name} - Password recovery for user {email}"
    link = f"{settings.FRONTEND_HOST}/reset-password?token={token}"
    html_content = render_email_template(
        template_name="reset_password.html",
        context={
            "project_name": settings.PROJECT_NAME,
            "username": email,
            "email": email_to,
            "valid_hours": settings.EMAIL_RESET_TOKEN_EXPIRE_HOURS,
            "link": link,
        },
    )
    return EmailData(html_content=html_content, subject=subject)


def generate_new_account_email(email_to: str, username: str, token: str) -> EmailData:
    project_name = settings.PROJECT_NAME
    subject = f"{project_name} - New account for user {username}"
    link = f"{settings.FRONTEND_HOST}/reset-password?token={token}"
    html_content = render_email_template(
        template_name="new_account.html",
        context={
            "project_name": settings.PROJECT_NAME,
            "username": username,
            "email": email_to,
            "valid_hours": settings.EMAIL_RESET_TOKEN_EXPIRE_HOURS,
            "link": link,
        },
    )
    return EmailData(html_content=html_content, subject=subject)


def generate_account_activation_email(
    email_to: str, username: str, token: str
) -> EmailData:
    project_name = settings.PROJECT_NAME
    subject = f"{project_name} - Account activation"
    link = f"{settings.FRONTEND_HOST}/activate-account?token={token}"
    html_content = render_email_template(
        template_name="activate_account.html",
        context={
            "project_name": settings.PROJECT_NAME,
            "username": username,
            "email": email_to,
            "valid_hours": settings.EMAIL_RESET_TOKEN_EXPIRE_HOURS,
            "link": link,
        },
    )
    return EmailData(html_content=html_content, subject=subject)


def generate_change_email_email(email_to: str, username: str, token: str) -> EmailData:
    """The confirmation link sent to the address an account wants to switch to."""
    project_name = settings.PROJECT_NAME
    subject = f"{project_name} - Confirm your new email address"
    link = f"{settings.FRONTEND_HOST}/confirm-email?token={token}"
    html_content = render_email_template(
        template_name="change_email.html",
        context={
            "project_name": settings.PROJECT_NAME,
            "username": username,
            "email": email_to,
            "valid_hours": settings.EMAIL_RESET_TOKEN_EXPIRE_HOURS,
            "link": link,
        },
    )
    return EmailData(html_content=html_content, subject=subject)


def generate_email_change_notice_email(email_to: str, new_email: str) -> EmailData:
    """The heads-up sent to the current address when a change is requested."""
    project_name = settings.PROJECT_NAME
    subject = f"{project_name} - Email change requested"
    html_content = render_email_template(
        template_name="email_change_notice.html",
        context={
            "project_name": settings.PROJECT_NAME,
            "email": email_to,
            "new_email": new_email,
        },
    )
    return EmailData(html_content=html_content, subject=subject)


def generate_account_approved_email(email_to: str, username: str) -> EmailData:
    project_name = settings.PROJECT_NAME
    subject = f"{project_name} - Account approved"
    link = f"{settings.FRONTEND_HOST}/login"
    html_content = render_email_template(
        template_name="account_approved.html",
        context={
            "project_name": project_name,
            "username": username,
            "email": email_to,
            "link": link,
        },
    )
    return EmailData(html_content=html_content, subject=subject)


def generate_signup_pending_approval_email(email: str) -> EmailData:
    project_name = settings.PROJECT_NAME
    subject = f"{project_name} - {email} is awaiting approval"
    html_content = render_email_template(
        template_name="signup_pending_approval.html",
        context={
            "project_name": project_name,
            "email": email,
            "link": f"{settings.FRONTEND_HOST}/admin/users?status=pending",
        },
    )
    return EmailData(html_content=html_content, subject=subject)


def generate_run_finished_email(
    tool_name: str, run_id: str, run_status: RunStatus
) -> EmailData:
    project_name = settings.PROJECT_NAME
    subject = f"{project_name} - {tool_name} {run_status.value}!"
    link = f"{settings.FRONTEND_HOST}/runs/{run_id}"
    html_content = render_email_template(
        template_name=f"run_{run_status.value}.html",
        context={
            "project_name": settings.PROJECT_NAME,
            "tool_name": tool_name,
            "link": link,
        },
    )
    return EmailData(html_content=html_content, subject=subject)
