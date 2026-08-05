"""URL helpers for externally visible links."""

import os
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse

from flask import request, url_for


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


def card_return_url(card) -> str:
    """Where to send the browser after a plain form POST on ``card``.

    Inside a binder view every card's editor is an inlined modal, so a submit
    from there should land back on that same view with the modal reopened
    (``?card=<id>``) — not on the card's standalone page. Anywhere else (the
    card page itself, a deep link, an email) goes to the card page.

    Only the referrer's *path* is reused, and only when it matches this
    binder's view URL, so this can't be steered into an off-site redirect.
    """
    binder = card.binder
    workspace = binder.workspace
    board = url_for("binder.show", slug=workspace.slug, binder_slug=binder.slug)

    ref = urlparse(request.referrer or "")
    same_origin = not ref.netloc or ref.netloc == urlparse(request.host_url).netloc
    if same_origin and ref.path == board:
        query = [(k, v) for k, v in parse_qsl(ref.query) if k != "card"]
        query.append(("card", str(card.id)))
        return f"{board}?{urlencode(query)}"

    return url_for(
        "binder.card_page",
        slug=workspace.slug,
        binder_slug=binder.slug,
        card_slug=card.slug,
    )
