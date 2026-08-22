"""Billing — the Team plan, on Stripe subscriptions.

Two plans, priced per workspace (never per seat — a Team workspace can hold any
number of staff and any number of client logins):

    Free — personal use, no card, no expiry.
    Team — $20/month, flat.

Shape of the integration (Stripe's Billing quickstart, server-side):
    1. `start_checkout` creates a Checkout Session in `subscription` mode and
       hands back its hosted URL. Stripe collects the card and creates the
       subscription; we never see payment details.
    2. Stripe redirects back to routes/billing.done, which calls
       `sync_checkout_session` so the plan flips the moment the customer
       lands — no webhook required for the happy path.
    3. Everything after that first payment (renewals, failures, cancellations,
       card updates, upgrades made from the Customer Portal) arrives as a
       webhook and goes through `handle_event`.

Stripe is the source of truth. Every sync path re-reads the Subscription object
from the API rather than trusting the event payload, which also makes
out-of-order webhook delivery harmless: whoever writes last writes the current
state, not a stale one.

Configure via env (see .env.example):
    STRIPE_SECRET_KEY       required — sk_/rk_ key, sandbox or live
    STRIPE_PUBLIC_KEY       optional here — kept for client-side use, and
                            checked against the secret key so a test/live
                            mix-up surfaces as a warning, not a silent failure
    STRIPE_WEBHOOK_SECRET   required to accept webhooks (whsec_...)
    STRIPE_PRICE_ID_USD     optional — pin the exact USD Price instead of
                            letting the sandbox auto-create one (required in
                            live mode). STRIPE_PRICE_ID (no suffix) is still
                            read as a fallback for this one.
    STRIPE_PRICE_ID_BRL     optional — same, for the BRL Price

Stripe Tax is deliberately NOT enabled (no `automatic_tax`): it collects
nothing until there's an active tax registration, so turning it on before then
would only look like tax is handled. Revisit before charging EU/US customers.

Currency is picked, never asked for: `detect_currency` geolocates the
visitor's IP (ipapi.co) rather than reading Accept-Language — "coming from
Brazil" is a location fact, not a language preference, and plenty of
Brazilian setups run an English browser/OS, which made a language-based
heuristic wrong in practice. The lookup result is cached on the session so a
repeat page view doesn't re-hit the API, and Accept-Language is kept as a
fallback for when the IP can't be geolocated at all (localhost/private
addresses in dev, or the lookup service being unreachable) rather than
guessing USD outright. Once a workspace has actually subscribed, its currency
is pinned to whatever Stripe billed it in (see `_apply`) so it can never
appear to change based on where someone later happens to browse from.
"""

import datetime
import ipaddress
import logging
import os
import ssl
import urllib.error
import urllib.request
from typing import Any

from flask import request, session
import stripe

from models import Subscription, Workspace, WorkspaceMember
from services.ratelimit import client_ip

try:
    import certifi

    _SSL_CTX: ssl.SSLContext | None = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    _SSL_CTX = None

log = logging.getLogger(__name__)


# ── The catalogue ──────────────────────────────────────────────────────────
# One Product per plan the customer can pick (Free needs no Stripe object).
TEAM_PRODUCT_NAME = "Binders Team"

# One Price per currency for the same Team plan. Stable lookup-key handles, so
# the code never hardcodes a price id and the sandbox and production can hold
# different ones. `fallback_cents` only matters in test mode, where a missing
# price is auto-created — it's never used once a real Price exists in Stripe.
CURRENCIES = {
    "usd": {
        "price_env": "STRIPE_PRICE_ID_USD",
        "lookup_key": "binders_team_monthly_usd",
        "fallback_cents": 2000,
        "symbol": "$",
    },
    "brl": {
        "price_env": "STRIPE_PRICE_ID_BRL",
        "lookup_key": "binders_team_monthly_brl",
        "fallback_cents": 10000,
        "symbol": "R$",
    },
}
DEFAULT_CURRENCY = "usd"

# Labels Checkout Sessions in the Dashboard so this flow can be compared with
# any later one. Stripe asks for an 8-letter random suffix; keep it fixed here
# so every session from this code path groups together.
INTEGRATION_IDENTIFIER = "binders_team_upgrade_qxdvmwrt"

# Statuses that still grant Team features. `past_due` is included on purpose:
# Stripe is retrying the card and dunning the customer, and cutting a paying
# team off mid-retry is a worse outcome than a few days of unpaid access.
ENTITLED_STATUSES = frozenset({"trialing", "active", "past_due"})

# Events worth acting on. Anything else is acknowledged and ignored, so adding
# a webhook endpoint in the Dashboard with "all events" selected is harmless.
HANDLED_EVENTS = frozenset(
    {
        "checkout.session.completed",
        "customer.subscription.created",
        "customer.subscription.updated",
        "customer.subscription.deleted",
        "invoice.paid",
        "invoice.payment_failed",
    }
)

PLAN_LABELS = {"free": "Free", "team": "Team"}


class BillingError(RuntimeError):
    """Raised when a billing operation can't complete.

    Carries a message that is safe to show the user — the routes flash it.
    """


# ── Configuration ──────────────────────────────────────────────────────────


def _secret_key() -> str | None:
    return (os.environ.get("STRIPE_SECRET_KEY") or "").strip() or None


def publishable_key() -> str | None:
    return (os.environ.get("STRIPE_PUBLIC_KEY") or "").strip() or None


def webhook_secret() -> str | None:
    return (os.environ.get("STRIPE_WEBHOOK_SECRET") or "").strip() or None


def is_configured() -> bool:
    """True when checkout can be attempted at all."""
    return bool(_secret_key())


def _key_mode(key: str) -> str:
    return "test" if "_test_" in key else "live"


def is_test_mode() -> bool:
    key = _secret_key()
    return bool(key) and _key_mode(key) == "test"


def config_error() -> str | None:
    """A human-readable reason billing is misconfigured, or None if it's fine.

    The Billing page shows this instead of an Upgrade button, which beats
    letting someone click through to a 500.
    """
    secret = _secret_key()
    if not secret:
        return (
            "Stripe isn’t configured on this server — set STRIPE_SECRET_KEY "
            "(and STRIPE_PUBLIC_KEY) to enable upgrades."
        )
    public = publishable_key()
    if public and _key_mode(public) != _key_mode(secret):
        return (
            f"Stripe keys don’t match: STRIPE_SECRET_KEY is a "
            f"{_key_mode(secret)} key but STRIPE_PUBLIC_KEY is a "
            f"{_key_mode(public)} key."
        )
    return None


_client_cache: tuple[str, Any] | None = None


def _client() -> Any:
    """The Stripe client for the configured key, built once per key.

    Cached on the key itself so editing .env (the dev server reloads on it)
    picks up a rotated key instead of reusing a client bound to the old one.
    """
    global _client_cache
    key = _secret_key()
    if not key:
        raise BillingError(config_error() or "Stripe isn’t configured.")
    if _client_cache is None or _client_cache[0] != key:
        _client_cache = (key, stripe.StripeClient(key))
    return _client_cache[1]


# ── Currency ───────────────────────────────────────────────────────────────

GEO_ENDPOINT = "https://ipapi.co/{ip}/country/"
# No IP in the path: geolocates whoever is making *this* HTTP call. Useless in
# production (that's always this server, not the visitor), but on a laptop
# running the dev server with no reverse proxy in front of it, the visitor's
# address is unroutable localhost/LAN — this instead resolves to wherever the
# laptop's own connection actually is, which is what local testing needs.
GEO_SELF_ENDPOINT = "https://ipapi.co/country/"
# Runs inline on a page render for anyone without a cached result yet, so this
# is a hard cap, not the expected latency (ipapi.co typically answers in well
# under a second) — a slow or dead lookup service must not hang the page.
GEO_TIMEOUT = 2


def _is_geolocatable(ip: str) -> bool:
    """False for addresses no geolocation service can place: localhost, LAN
    addresses in dev, or anything before a reverse proxy sets X-Forwarded-For.
    """
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return not (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_reserved
        or addr.is_unspecified
    )


def _geolocate_country() -> str | None:
    """Two-letter country code for the current request's IP, or None if it
    can't be determined — a network hiccup or ipapi.co being down fails this
    way rather than raising, since a broken geolocation lookup must never
    break the page that's asking for a price.
    """
    ip = client_ip()
    url = GEO_ENDPOINT.format(ip=ip) if _is_geolocatable(ip) else GEO_SELF_ENDPOINT
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "binders"})
        with urllib.request.urlopen(req, timeout=GEO_TIMEOUT, context=_SSL_CTX) as r:
            code = r.read().decode("utf-8", errors="replace").strip().upper()
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        # Falls back to Accept-Language (see detect_currency) — logged so a
        # persistently failing lookup (bad egress rules, ipapi.co down) shows
        # up somewhere instead of silently degrading forever.
        log.warning("Currency geolocation failed for %s: %s", ip, e)
        return None
    if len(code) != 2 or not code.isalpha():
        log.warning("Currency geolocation returned unexpected country code %r for %s", code, ip)
        return None
    return code


def _currency_from_language() -> str:
    """"brl" for a visitor whose browser asks for Portuguese, else "usd" — the
    fallback for when the IP can't be geolocated at all.
    """
    header = request.headers.get("Accept-Language") or ""
    for tag in header.split(","):
        lang = tag.split(";", 1)[0].strip().lower()
        if lang.startswith("pt"):
            return "brl"
    return DEFAULT_CURRENCY


def detect_currency() -> str:
    """"brl" for a visitor geolocated to Brazil, else "usd".

    Cached on the session so a repeat page view from the same browser doesn't
    re-hit the geolocation API. Must be called inside a Flask request context
    (every real caller is a route or something rendered while handling one).
    """
    cached = session.get("_currency")
    if cached in CURRENCIES:
        return cached

    country = _geolocate_country()
    if country == "BR":
        currency = "brl"
    elif country is not None:
        currency = "usd"
    else:
        currency = _currency_from_language()

    session["_currency"] = currency
    return currency


def active_currency(workspace: Workspace | None = None) -> str:
    """The currency to show — and, at checkout, to charge — for `workspace`.

    A workspace that has already subscribed keeps the currency Stripe billed
    it in (stamped onto `workspace.currency` by `_apply`), so its price never
    appears to change just because an admin happens to browse from a
    different country later. Anything before that first subscription —
    including the checkout that creates it — goes by the current request.
    """
    if workspace is not None:
        row = for_workspace(workspace)
        if row.subscription_id:
            stored = (workspace.currency or "").strip().lower()
            if stored in CURRENCIES:
                return stored
    return detect_currency()


def _format_amount(cents: int, currency: str) -> str:
    """"$20" / "R$100" / "R$19,90" — the two currencies this app knows about,
    without pulling in Babel for a decimal-separator convention."""
    amount = cents / 100
    symbol = CURRENCIES.get(currency, {}).get("symbol", "")
    whole = amount == int(amount)
    if whole:
        return f"{symbol}{int(amount)}"
    text = f"{amount:.2f}"
    if currency == "brl":
        text = text.replace(".", ",")
    return f"{symbol}{text}"


# ── The Team price ─────────────────────────────────────────────────────────

_price_id_cache: dict[str, str] = {}
_price_amount_cache: dict[str, tuple[int, str]] = {}


def team_price_id(currency: str = DEFAULT_CURRENCY) -> str:
    """Resolve the Price to charge for `currency`, creating it in a sandbox if
    it's missing.

    Order: the currency's STRIPE_PRICE_ID_* env var (STRIPE_PRICE_ID, no
    suffix, is also honored for USD so an existing deploy keeps working),
    then the price carrying that currency's lookup key, then (test mode only)
    create the Product + Price. Live mode refuses to invent catalogue objects
    — a production price should be a deliberate act in the Dashboard, pinned
    via the env var or given the lookup key.
    """
    currency = currency if currency in CURRENCIES else DEFAULT_CURRENCY
    cfg = CURRENCIES[currency]

    pinned = (os.environ.get(cfg["price_env"]) or "").strip()
    if not pinned and currency == "usd":
        pinned = (os.environ.get("STRIPE_PRICE_ID") or "").strip()
    if pinned:
        return pinned

    key = f"{_secret_key() or ''}:{currency}"
    if key in _price_id_cache:
        return _price_id_cache[key]

    client = _client()
    found = client.v1.prices.list(
        {"lookup_keys": [cfg["lookup_key"]], "active": True, "limit": 1}
    )
    if found.data:
        _price_id_cache[key] = found.data[0].id
        return found.data[0].id

    if not is_test_mode():
        raise BillingError(
            f"No Team price found in Stripe for {currency.upper()}. Create a "
            f"recurring price with lookup key “{cfg['lookup_key']}”, or set "
            f"{cfg['price_env']}."
        )

    product = client.v1.products.create(
        {
            "name": TEAM_PRODUCT_NAME,
            "description": "Binders for teams — unlimited staff, unlimited client logins.",
        }
    )
    price = client.v1.prices.create(
        {
            "product": product.id,
            "unit_amount": cfg["fallback_cents"],
            "currency": currency,
            "recurring": {"interval": "month"},
            "lookup_key": cfg["lookup_key"],
            # An archived price may still be holding the lookup key; take it.
            "transfer_lookup_key": True,
        }
    )
    _price_id_cache[key] = price.id
    return price.id


def _price_amount(price_id: str, currency: str) -> tuple[int, str]:
    """(cents, currency) for `price_id`, fetched once and cached for the life
    of the process — same idea as `_price_id_cache` above: a Price is set once
    in the Dashboard and isn't expected to change under a running server.
    """
    if price_id in _price_amount_cache:
        return _price_amount_cache[price_id]
    fallback = (CURRENCIES.get(currency) or CURRENCIES[DEFAULT_CURRENCY])["fallback_cents"]
    try:
        price = _client().v1.prices.retrieve(price_id)
        cents = int(_get(price, "unit_amount") or fallback)
        price_currency = _get(price, "currency") or currency
    except stripe.StripeError:
        cents, price_currency = fallback, currency
    _price_amount_cache[price_id] = (cents, price_currency)
    return _price_amount_cache[price_id]


def team_price_display(currency: str = DEFAULT_CURRENCY) -> str:
    """"$20" or "R$100" — the headline number, read from the actual Stripe
    Price so the two currencies' displays can never drift from what Stripe
    charges.
    """
    currency = currency if currency in CURRENCIES else DEFAULT_CURRENCY
    try:
        price_id = team_price_id(currency)
        cents, price_currency = _price_amount(price_id, currency)
    except (BillingError, stripe.StripeError):
        # Not configured for this currency yet (e.g. BRL price missing in live
        # mode), or Stripe itself is unreachable/misconfigured — this renders
        # on the public landing page, so a Stripe hiccup must never take it
        # down. Show a plausible number instead of a broken page.
        cents, price_currency = CURRENCIES[currency]["fallback_cents"], currency
    return _format_amount(cents, price_currency)


# ── Local state ────────────────────────────────────────────────────────────


def for_workspace(workspace: Workspace) -> Subscription:
    """The workspace's billing row, created on first look (Free by default)."""
    row, _ = Subscription.get_or_create(workspace=workspace)
    return row


def is_team(workspace: Workspace) -> bool:
    """Whether `workspace` currently has the paid plan."""
    return for_workspace(workspace).plan == "team"


def plan_label(subscription: Subscription) -> str:
    return PLAN_LABELS.get(subscription.plan, subscription.plan.title())


# ── Entitlements ───────────────────────────────────────────────────────────
# Free is for one person: everything about the workspace itself (binders,
# cards, fields, views, AI, imports, forms, dashboards) is unrestricted, and
# what Team buys is *other people* — staff seats and client logins.
#
# The gates below are checked where a seat or a login is CREATED (an invite
# made, an invite accepted, a binder switched into an identity source). They
# never revoke one that already exists: a workspace that lands on Free with
# five members and a signed-in client keeps all of them working and simply
# can't add the sixth. Anything else would lock people out of their own data
# over a billing state, and would take client portals down with it.

TEAM_ONLY_FEATURES = {
    "members": "Inviting people into a workspace",
    "accounts": "Turning cards into logins for clients or agents",
    "forms": "A public intake form",
}

# Features that a Free workspace loses only once it is down to one person.
# Same reasoning as the note above: a workspace that downgraded to Free with a
# team (or a client portal) still in it keeps the collaboration surfaces it was
# already using — what it can't do is start a new one.
SOLO_GATED_FEATURES = frozenset({"forms"})


def team_only_message(feature: str, workspace: Workspace | None = None) -> str:
    """The one sentence shown at a gate — server flash and UI nudge alike."""
    what = TEAM_ONLY_FEATURES.get(feature, "This")
    price = team_price_display(active_currency(workspace))
    return (
        f"{what} is part of the Team plan — {price}/month for a "
        f"team of any size, with unlimited client logins."
    )


def gate(workspace: Workspace, feature: str) -> str | None:
    """None when `workspace` may use `feature`, else why it may not.

    Call sites read as `if (denial := billing.gate(ws, "members")):` — one
    lookup that answers the question and supplies the wording.
    """
    if is_team(workspace):
        return None
    if feature in SOLO_GATED_FEATURES and not is_solo(workspace):
        return None
    return team_only_message(feature, workspace)


# ── One-person workspaces ──────────────────────────────────────────────────
# Notifications and a public intake form only exist because of other people. On
# a workspace of one they are chrome that can never do anything, so the UI drops
# them rather than showing surfaces that stay empty forever. This one is
# membership, not plan: the moment a second person is in the workspace they come
# back, and a Team workspace never loses them.
#
# A card's assignee is gated on the plan instead (`is_team`, checked in the
# templates): Free is a single seat, so there is never anyone else to assign to.
# Hiding it never clears what's stored — an assignment made on Team survives a
# downgrade and shows again on the way back up.


def is_solo(workspace: Workspace) -> bool:
    """True when `workspace` is on Free and holds exactly one person.

    Client and agent logins are WorkspaceMember rows too (see the model), so a
    Free workspace with a grandfathered portal login is not solo — its owner
    still has someone to be notified by.
    """
    if is_team(workspace):
        return False
    people = (
        WorkspaceMember.select()
        .where(WorkspaceMember.workspace == workspace)
        .count()
    )
    return people <= 1


# ── Checkout ───────────────────────────────────────────────────────────────


def _ensure_customer(
    subscription: Subscription, workspace: Workspace, email: str
) -> str:
    """The Stripe Customer for this workspace, created or re-created as needed.

    A customer deleted in the Dashboard would otherwise break checkout forever,
    so a stored id that no longer resolves is replaced rather than trusted.
    """
    client = _client()
    if subscription.customer_id:
        try:
            existing = client.v1.customers.retrieve(subscription.customer_id)
            if not _get(existing, "deleted", False):
                return existing.id
        except stripe.InvalidRequestError:
            pass  # gone in Stripe — fall through and make a new one

    customer = client.v1.customers.create(
        {
            "email": email,
            "name": workspace.name,
            "metadata": {
                "workspace_id": str(workspace.id),
                "workspace_slug": workspace.slug,
            },
        }
    )
    subscription.customer_id = customer.id
    subscription.updated_at = datetime.datetime.now()
    subscription.save()
    return customer.id


def start_checkout(
    workspace: Workspace, *, email: str, success_url: str, cancel_url: str
) -> str:
    """Create a subscription Checkout Session; returns the URL to send them to."""
    row = for_workspace(workspace)
    if row.subscription_id and row.plan == "team":
        raise BillingError("This workspace is already on the Team plan.")

    client = _client()
    customer = _ensure_customer(row, workspace, email)
    currency = active_currency(workspace)
    try:
        session = client.v1.checkout.sessions.create(
            {
                "mode": "subscription",
                "customer": customer,
                # No payment_method_types: Stripe picks the eligible methods
                # from the Dashboard settings, which converts better than
                # hardcoding cards.
                "line_items": [{"price": team_price_id(currency), "quantity": 1}],
                "client_reference_id": f"workspace:{workspace.id}",
                "subscription_data": {
                    "metadata": {
                        "workspace_id": str(workspace.id),
                        "workspace_slug": workspace.slug,
                    }
                },
                "allow_promotion_codes": True,
                "success_url": success_url,
                "cancel_url": cancel_url,
                "integration_identifier": INTEGRATION_IDENTIFIER,
            }
        )
    except stripe.StripeError as e:
        raise BillingError(_message(e))
    if not session.url:
        raise BillingError("Stripe didn’t return a checkout URL. Please try again.")
    return session.url


def portal_url(workspace: Workspace, *, return_url: str) -> str:
    """A Customer Portal session URL: invoices, card changes, cancellation.

    Self-service management is entirely Stripe's — we don't rebuild any of it.
    """
    row = for_workspace(workspace)
    if not row.customer_id:
        raise BillingError("This workspace doesn’t have a Stripe customer yet.")
    try:
        session = _client().v1.billing_portal.sessions.create(
            {"customer": row.customer_id, "return_url": return_url}
        )
    except stripe.StripeError as e:
        raise BillingError(_message(e))
    return session.url


def _message(error: stripe.StripeError) -> str:
    """The user-facing half of a Stripe error."""
    return getattr(error, "user_message", None) or str(error) or "Stripe rejected that request."


# ── Syncing Stripe → us ────────────────────────────────────────────────────


def _get(obj: Any, name: str, default: Any = None) -> Any:
    """Read one field off a Stripe object.

    Stripe's returned objects expose fields as attributes and are NOT dicts
    (`.get()` on one raises), while webhook payloads are handled as plain dicts
    — this reads either without caring which it got.
    """
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    value = getattr(obj, name, default)
    return default if value is None else value


def _id_of(value: Any) -> str | None:
    """A Stripe id from either an expanded object or a bare id string."""
    if value is None:
        return None
    if isinstance(value, str):
        return value or None
    return _get(value, "id")


def _period_end(stripe_subscription: Any) -> datetime.datetime | None:
    """When the paid-through window ends.

    Current API versions carry the period on each subscription item rather than
    on the subscription; older ones put it on the subscription itself. Read
    whichever is present so this survives an API-version bump either way.
    """
    stamp = _get(stripe_subscription, "current_period_end")
    if not stamp:
        items = _get(stripe_subscription, "items")
        stamps = [
            _get(item, "current_period_end") for item in (_get(items, "data") or [])
        ]
        stamps = [s for s in stamps if s]
        stamp = max(stamps) if stamps else None
    if not stamp:
        return None
    return datetime.datetime.fromtimestamp(int(stamp))


def _subscription_currency(stripe_subscription: Any) -> str | None:
    """The currency Stripe is actually billing this subscription in, if any.

    Read the same defensive way `_period_end` reads its field: the top-level
    `currency` on current API versions, falling back to the first item's price
    on older ones.
    """
    currency = _get(stripe_subscription, "currency")
    if not currency:
        items = _get(stripe_subscription, "items")
        for item in _get(items, "data") or []:
            currency = _get(_get(item, "price"), "currency")
            if currency:
                break
    return str(currency).lower() if currency else None


def _row_for_stripe_subscription(stripe_subscription: Any) -> Subscription | None:
    """Find the local row a Stripe subscription belongs to.

    By workspace_id metadata first (we stamp it at checkout), then by the
    subscription or customer id we already stored — which covers subscriptions
    created straight from the Dashboard, where there's no metadata to read.
    """
    workspace_id = _get(_get(stripe_subscription, "metadata"), "workspace_id")
    if workspace_id:
        workspace = Workspace.get_or_none(Workspace.id == workspace_id)
        if workspace is not None:
            return for_workspace(workspace)

    row = Subscription.get_or_none(
        Subscription.subscription_id == _get(stripe_subscription, "id")
    )
    if row:
        return row
    customer_id = _id_of(_get(stripe_subscription, "customer"))
    if customer_id:
        return Subscription.get_or_none(Subscription.customer_id == customer_id)
    return None


def _apply(row: Subscription, stripe_subscription: Any) -> Subscription:
    status = _get(stripe_subscription, "status", "") or ""
    row.status = status
    row.plan = "team" if status in ENTITLED_STATUSES else "free"
    row.subscription_id = _get(stripe_subscription, "id")
    row.customer_id = (
        _id_of(_get(stripe_subscription, "customer")) or row.customer_id
    )
    row.current_period_end = _period_end(stripe_subscription)
    row.cancel_at_period_end = bool(
        _get(stripe_subscription, "cancel_at_period_end", False)
    )
    row.updated_at = datetime.datetime.now()
    row.save()

    # Pin the workspace to whatever currency Stripe actually billed it in, so
    # `active_currency` stops guessing from the request once there's a real
    # answer — see its docstring.
    currency = _subscription_currency(stripe_subscription)
    if currency in CURRENCIES and (row.workspace.currency or "").lower() != currency:
        row.workspace.currency = currency.upper()
        row.workspace.save()

    return row


def sync_subscription(subscription_id: str) -> Subscription | None:
    """Re-read one subscription from Stripe and store its current state."""
    try:
        stripe_subscription = _client().v1.subscriptions.retrieve(subscription_id)
    except stripe.StripeError as e:
        raise BillingError(_message(e))
    row = _row_for_stripe_subscription(stripe_subscription)
    if row is None:
        return None
    return _apply(row, stripe_subscription)


def sync_checkout_session(session_id: str, workspace: Workspace) -> Subscription:
    """Sync on the Checkout return trip, before any webhook has arrived.

    The session must belong to `workspace` — the id travels in a URL the user
    controls, so a session from someone else's checkout must not be able to
    upgrade this workspace.
    """
    try:
        session = _client().v1.checkout.sessions.retrieve(session_id)
    except stripe.StripeError as e:
        raise BillingError(_message(e))

    if _get(session, "client_reference_id") != f"workspace:{workspace.id}":
        raise BillingError("That checkout session belongs to another workspace.")

    row = for_workspace(workspace)
    subscription_id = _id_of(_get(session, "subscription"))
    if not subscription_id:
        # Paid by a method that settles later (or the session was abandoned):
        # leave the plan alone and let the webhook finish the job.
        return row
    synced = sync_subscription(subscription_id)
    return synced or row


# ── Webhooks ───────────────────────────────────────────────────────────────


def handle_event(payload: bytes, signature: str | None) -> str:
    """Verify a webhook and apply it. Returns a one-line log description.

    Raises BillingError when the endpoint isn't configured, and lets Stripe's
    own SignatureVerificationError/ValueError propagate so the route can answer
    400 — an unverified payload is never acted on.
    """
    secret = webhook_secret()
    if not secret:
        raise BillingError("STRIPE_WEBHOOK_SECRET isn’t set on this server.")

    event = stripe.Webhook.construct_event(payload, signature or "", secret)
    kind = event["type"]
    if kind not in HANDLED_EVENTS:
        return f"ignored {kind}"

    obj = event["data"]["object"]
    subscription_id: str | None
    if kind == "checkout.session.completed":
        subscription_id = _id_of(_get(obj, "subscription"))
    elif kind.startswith("customer.subscription."):
        subscription_id = _id_of(_get(obj, "id"))
    else:
        # invoice.paid | invoice.payment_failed. Recent API versions moved the
        # invoice's subscription under parent.subscription_details; older ones
        # put it straight on the invoice.
        subscription_id = _id_of(_get(obj, "subscription")) or _id_of(
            _get(_get(_get(obj, "parent"), "subscription_details"), "subscription")
        )

    if not subscription_id:
        return f"{kind}: no subscription attached"

    row = sync_subscription(subscription_id)
    if row is None:
        return f"{kind}: {subscription_id} matched no workspace"
    return f"{kind}: workspace {row.workspace_id} → {row.plan} ({row.status})"
