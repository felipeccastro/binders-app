"""Centralised transactional email sending via Postmark.

Every outbound email in the app goes through `Mailer` so there's a single
place that holds the Postmark token, the sender identity, and the HTTP
plumbing. Higher-level helpers (e.g. `send_invite`) render a Jinja email
template against the shared `email/_layout.html` base and hand the result to
`send`.
"""

import json
import os
import re
import ssl
import urllib.error
import urllib.request

from flask import render_template

try:
    import certifi

    # Python.org installs on macOS ship without a system CA bundle, so an
    # HTTPS call to api.postmarkapp.com fails with CERTIFICATE_VERIFY_FAILED.
    # certifi gives us a portable trust store that just works (same approach
    # as services/ai.py).
    _SSL_CTX: ssl.SSLContext | None = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    _SSL_CTX = None


class MailerError(RuntimeError):
    """Raised when an email can't be sent. Routes surface the message."""


class Mailer:
    """Thin wrapper around the Postmark HTTP API."""

    APP_NAME = "Binders"
    API_URL = "https://api.postmarkapp.com/email"
    TIMEOUT = 30

    @staticmethod
    def _token() -> str | None:
        # Re-read on each call so a freshly-edited .env is picked up via the
        # dev-server auto-reload, mirroring how the AI backend reads its key.
        return os.environ.get("POSTMARK_API_KEY") or None

    @staticmethod
    def _from_address() -> str:
        # Must be a verified sender signature (or domain) in your Postmark
        # account, otherwise Postmark rejects the send.
        return os.environ.get("POSTMARK_FROM", "no-reply@binders.app")

    @classmethod
    def send(
        cls,
        *,
        to: str,
        subject: str,
        html_body: str,
        text_body: str | None = None,
    ) -> dict:
        """Send a single email. Raises MailerError on any failure."""
        token = cls._token()
        if not token:
            raise MailerError(
                "Email isn't configured — set POSTMARK_API_KEY in your .env."
            )
        
        payload: dict[str, str] = {
            "From": cls._from_address(),
            "To": to,
            "Subject": subject,
            "HtmlBody": html_body,
            "TextBody": text_body or cls._html_to_text(html_body),
            "MessageStream": "outbound",
        }
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            cls.API_URL,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "X-Postmark-Server-Token": token,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(
                req, timeout=cls.TIMEOUT, context=_SSL_CTX
            ) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                # Postmark returns a JSON body with a human-readable "Message".
                parsed = json.loads(e.read().decode("utf-8", errors="replace"))
                detail = parsed.get("Message", "")
            except Exception:
                pass
            raise MailerError(detail or f"Postmark returned HTTP {e.code}.")
        except urllib.error.URLError as e:
            raise MailerError(f"Couldn't reach Postmark: {e.reason}")
        except (OSError, json.JSONDecodeError) as e:
            raise MailerError(f"Email error: {e}")

    @classmethod
    def send_invite(
        cls,
        *,
        invite,
        invite_url: str,
        message: str,
        inviter,
        workspace,
    ) -> dict:
        """Render and send a workspace invite email."""
        subject = f"{inviter.name} invited you to {workspace.name} on {cls.APP_NAME}"
        html_body = render_template(
            "email/invite.html",
            app_name=cls.APP_NAME,
            preheader=f"Join {workspace.name} on {cls.APP_NAME}.",
            message=message,
            invite_url=invite_url,
            inviter=inviter,
            workspace=workspace,
            invite=invite,
        )
        return cls.send(to=invite.email, subject=subject, html_body=html_body)

    @classmethod
    def send_password_reset(cls, *, user, reset_url: str, ttl_minutes: int) -> dict:
        """Render and send a password-reset link email."""
        subject = f"Reset your {cls.APP_NAME} password"
        html_body = render_template(
            "email/reset_password.html",
            app_name=cls.APP_NAME,
            preheader=f"Reset your {cls.APP_NAME} password.",
            user=user,
            reset_url=reset_url,
            ttl_minutes=ttl_minutes,
        )
        return cls.send(to=user.email, subject=subject, html_body=html_body)

    @staticmethod
    def _html_to_text(html: str) -> str:
        """Crude HTML→text fallback so every email ships a plain-text part."""
        text = re.sub(r"(?is)<(script|style).*?</\1>", "", html)
        text = re.sub(r"(?i)<br\s*/?>", "\n", text)
        text = re.sub(r"(?i)</(p|div|tr|h[1-6]|li)>", "\n", text)
        text = re.sub(r"<[^>]+>", "", text)
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
        return text.strip()
