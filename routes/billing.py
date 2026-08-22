"""Billing — the Team plan's checkout, its status page, and Stripe's webhook.

Two blueprints:
  * `bp` — /w/<slug>/billing, admin-only. Shows the current plan and hands off
    to Stripe for anything transactional (Checkout for the upgrade, the
    Customer Portal for cards/invoices/cancellation). No payment details, card
    forms, or price maths live in this app.
  * `webhook_bp` — /billing/webhook, unauthenticated by design. Stripe proves
    who it is with a signature over the raw body, so the view is @public (no
    session) and @csrf_exempt (no cookie, no form token). Both are safe *only*
    because services.billing.handle_event refuses to act on a payload it can't
    verify.
"""

import logging
from typing import Any

from flask import (
    Blueprint,
    flash,
    g,
    redirect,
    render_template,
    request,
    url_for,
)
import stripe

from services import billing
from services.auth import csrf_exempt, current_user, load_workspace, public, requires
from services.urls import public_url


log = logging.getLogger(__name__)

bp = Blueprint("billing", __name__, url_prefix="/w/<slug>/billing")
webhook_bp = Blueprint("billing_webhook", __name__, url_prefix="/billing")


@bp.url_value_preprocessor
def _load(endpoint: str | None, values: dict[str, Any] | None) -> None:
    if values is None or "slug" not in values:
        return
    slug = values.pop("slug")
    load_workspace(slug)


@bp.url_defaults
def _add_slug(endpoint: str, values: dict[str, Any]) -> None:
    if hasattr(g, "workspace") and "slug" not in values:
        values["slug"] = g.workspace.slug


@bp.route("/")
@requires("admin")
def show() -> Any:
    subscription = billing.for_workspace(g.workspace)
    return render_template(
        "billing/show.html",
        workspace=g.workspace,
        subscription=subscription,
        plan_label=billing.plan_label(subscription),
        team_price=billing.team_price_display(billing.active_currency(g.workspace)),
        config_error=billing.config_error(),
        test_mode=billing.is_test_mode(),
    )


@bp.route("/checkout", methods=["POST"])
@requires("admin")
def checkout() -> Any:
    """Start a Checkout Session and hand the browser to Stripe."""
    user = current_user()
    try:
        url = billing.start_checkout(
            g.workspace,
            email=user.email,
            success_url=public_url("billing.done", slug=g.workspace.slug)
            + "?session_id={CHECKOUT_SESSION_ID}",
            cancel_url=public_url("billing.show", slug=g.workspace.slug),
        )
    except billing.BillingError as e:
        flash(str(e), "error")
        return redirect(url_for("billing.show", slug=g.workspace.slug))
    # 303 so the browser turns the POST into a GET of Stripe's hosted page.
    return redirect(url, code=303)


@bp.route("/portal", methods=["POST"])
@requires("admin")
def portal() -> Any:
    """Hand off to Stripe's Customer Portal for cards, invoices, cancellation."""
    try:
        url = billing.portal_url(
            g.workspace,
            return_url=public_url("billing.show", slug=g.workspace.slug),
        )
    except billing.BillingError as e:
        flash(str(e), "error")
        return redirect(url_for("billing.show", slug=g.workspace.slug))
    return redirect(url, code=303)


@bp.route("/done")
@requires("admin")
def done() -> Any:
    """Where Stripe returns after a completed checkout.

    Syncs straight away so the plan is already Team when the page renders,
    rather than waiting on the webhook to land. Both paths are idempotent, so
    whichever arrives first is fine.
    """
    session_id = (request.args.get("session_id") or "").strip()
    if not session_id:
        return redirect(url_for("billing.show", slug=g.workspace.slug))
    try:
        subscription = billing.sync_checkout_session(session_id, g.workspace)
    except billing.BillingError as e:
        flash(str(e), "error")
        return redirect(url_for("billing.show", slug=g.workspace.slug))

    if subscription.plan == "team":
        flash("You’re on the Team plan — thanks for supporting Binders.", "success")
    else:
        # Payment is still settling (some methods confirm asynchronously).
        flash(
            "Payment received — we’ll switch this workspace to Team as soon as "
            "Stripe confirms it.",
            "success",
        )
    return redirect(url_for("billing.show", slug=g.workspace.slug))


@webhook_bp.route("/webhook", methods=["POST"])
@public
@csrf_exempt
def webhook() -> Any:
    """Stripe's side of the conversation: renewals, failures, cancellations."""
    try:
        summary = billing.handle_event(
            request.get_data(), request.headers.get("Stripe-Signature")
        )
    except (stripe.SignatureVerificationError, ValueError) as e:
        # Bad signature or unparseable body — never acted on.
        log.warning("Stripe webhook failed verification: %s", e)
        return {"error": "Invalid payload."}, 400
    except billing.BillingError as e:
        # Either the endpoint isn't configured (no signing secret) or Stripe
        # couldn't be read back. 503 asks Stripe to retry, so the event is
        # deferred rather than lost.
        log.warning("Stripe webhook not applied: %s", e)
        return {"error": str(e)}, 503

    log.info("Stripe webhook: %s", summary)
    return {"received": True}
