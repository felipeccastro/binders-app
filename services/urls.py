"""URL helpers for externally visible links."""

import os
from urllib.parse import urljoin

from flask import url_for


def public_url(endpoint: str, **values) -> str:
    """Build a URL using PUBLIC_BASE_URL when configured.

    Local development can omit PUBLIC_BASE_URL and still get normal Flask
    external URLs. Production mail links should not trust the request Host
    header, so configured deployments use this explicit base.
    """
    path = url_for(endpoint, **values)
    base = (os.environ.get("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    if not base:
        return url_for(endpoint, _external=True, **values)
    return urljoin(base + "/", path.lstrip("/"))
