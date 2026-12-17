# -*- coding: utf-8 -*-
"""mailer.py — sends the sign-up verification code

One job: deliver a 6-digit code over SMTP. Credentials come from Streamlit
Secrets (or environment variables for local runs). When they are absent,
`configured()` returns False and the sign-up tab falls back to the old
no-verification form, so a missing mail account never breaks the live app.

Keys (Secrets or environment variables of the same name):
    SMTP_HOST       e.g. smtp.qq.com / smtp.163.com / mail.smtp2go.com
    SMTP_PORT       465 (SSL) or 587 (STARTTLS); defaults to 465
    SMTP_USER       login account, usually the sending mailbox
    SMTP_PASSWORD   app password / API key, not the mailbox login password
    SMTP_FROM       sender address, defaults to SMTP_USER
"""
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr

REQUIRED = ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD")
DEFAULT_PORT = 465
SUBJECT = "[SH-05] Your sign-up verification code"
SUBJECTS = {"signup": "[SH-05] Your sign-up verification code",
            "reset": "[SH-05] Your password reset code"}
BRAND = "Portfolio Monitor & Rebalancing System"


def _get(key: str, default: str = "") -> str:
    """Secrets first, then environment; a missing Secrets key raises, so guard it."""
    try:
        import streamlit as st
        val = st.secrets.get(key, "")
        if val:
            return str(val).strip()
    except Exception:
        pass
    return (os.environ.get(key) or default).strip()


def configured() -> bool:
    return all(_get(k) for k in REQUIRED)


def missing_keys():
    return [k for k in REQUIRED if not _get(k)]


def _port() -> int:
    try:
        return int(_get("SMTP_PORT", str(DEFAULT_PORT)))
    except Exception:
        return DEFAULT_PORT


def _body(code: str, minutes: int, purpose: str = "signup") -> str:
    if purpose == "reset":
        head = "You asked to reset the password of your %s account.\n" % BRAND
        tail = ("If this was not you, ignore this email; the current password stays "
                "unchanged.\n")
    else:
        head = "You are creating an account for the %s.\n" % BRAND
        tail = "If this was not you, ignore this email; the address stays unclaimed.\n"
    return (
        "%s\n"
        "Verification code: %s\n"
        "Valid for %d minutes, single use.\n\n"
        "%s\n"
        "— %s\n"
        % (head, code, minutes, tail, BRAND)
    )


def send_code(to_email: str, code: str, minutes: int = 10, purpose: str = "signup"):
    """Send the code; returns (ok, message). Failures are returned, never raised.

    purpose: 'signup' for registration, 'reset' for a forgotten password. It only
    changes the subject line and the wording of the body.
    """
    if not configured():
        return False, "Mail service is not configured (missing %s)" % ", ".join(missing_keys())
    host = _get("SMTP_HOST")
    port = _port()
    user = _get("SMTP_USER")
    pwd = _get("SMTP_PASSWORD")
    sender = _get("SMTP_FROM") or user

    msg = EmailMessage()
    msg["Subject"] = SUBJECT
    msg["From"] = formataddr((BRAND, sender))
    msg["To"] = to_email
    msg.set_content(_body(code, minutes))

    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=20,
                                  context=ssl.create_default_context()) as s:
                s.login(user, pwd)
                s.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=20) as s:
                s.ehlo()
                s.starttls(context=ssl.create_default_context())
                s.login(user, pwd)
                s.send_message(msg)
    except Exception as exc:
        return False, "Sending failed: %s" % (str(exc)[:120] or type(exc).__name__)
    return True, "Code sent"
