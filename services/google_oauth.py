"""Google Sign-In (OAuth 2.0 authorization-code flow).

Dependency-free: uses urllib + certifi for the HTTPS calls, mirroring
services/mailer.py and services/ai.py. We never verify the id_token's JWT
signature ourselves — instead we exchange the code at Google's token endpoint
(which we call directly over TLS) and then read the profile from the userinfo
endpoint with the returned access token. Both hops are server-to-server to
Google over HTTPS, so the email we get is trustworthy.

Configure via env:
    GOOGLE_CLIENT_ID
    GOOGLE_CLIENT_SECRET
The OAuth consent screen's "Authorized redirect URI" must exactly match the
URL of the auth.google_callback route (see PUBLIC_BASE_URL for production).
"""

import json
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request

try:
    import certifi

    _SSL_CTX: ssl.SSLContext | None = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    _SSL_CTX = None


AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
USERINFO_ENDPOINT = "https://openidconnect.googleapis.com/v1/userinfo"
SCOPE = "openid email profile"
TIMEOUT = 30


class GoogleOAuthError(RuntimeError):
    """Raised when the Google sign-in flow can't complete."""


def client_id() -> str | None:
    return os.environ.get("GOOGLE_CLIENT_ID") or None


def _client_secret() -> str | None:
    return os.environ.get("GOOGLE_CLIENT_SECRET") or None


def is_configured() -> bool:
    return bool(client_id() and _client_secret())


def build_auth_url(*, redirect_uri: str, state: str) -> str:
    """Authorization URL to send the browser to for consent."""
    params = {
        "response_type": "code",
        "client_id": client_id() or "",
        "redirect_uri": redirect_uri,
        "scope": SCOPE,
        "state": state,
        "access_type": "online",
        "prompt": "select_account",
    }
    return AUTH_ENDPOINT + "?" + urllib.parse.urlencode(params)


def exchange_code(*, code: str, redirect_uri: str) -> dict:
    """Trade the authorization code for tokens at Google's token endpoint."""
    data = urllib.parse.urlencode(
        {
            "code": code,
            "client_id": client_id() or "",
            "client_secret": _client_secret() or "",
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        TOKEN_ENDPOINT,
        data=data,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
        method="POST",
    )
    return _request_json(req, "token exchange")


def fetch_userinfo(access_token: str) -> dict:
    """Read the signed-in user's profile (email, name, email_verified)."""
    req = urllib.request.Request(
        USERINFO_ENDPOINT,
        headers={"Authorization": f"Bearer {access_token}"},
        method="GET",
    )
    return _request_json(req, "profile lookup")


def _request_json(req: urllib.request.Request, what: str) -> dict:
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=_SSL_CTX) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            parsed = json.loads(e.read().decode("utf-8", errors="replace"))
            detail = parsed.get("error_description") or parsed.get("error") or ""
        except Exception:
            pass
        raise GoogleOAuthError(detail or f"Google {what} failed (HTTP {e.code}).")
    except urllib.error.URLError as e:
        raise GoogleOAuthError(f"Couldn't reach Google: {e.reason}")
    except (OSError, json.JSONDecodeError) as e:
        raise GoogleOAuthError(f"Google {what} error: {e}")
