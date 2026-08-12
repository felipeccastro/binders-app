"""Contact support: file a ticket into the Binders team's own Support binder.

One endpoint, POSTed by the Contact support modal that the shell puts in every
workspace sidebar. The route is workspace-scoped only so the ticket can say
where the user was standing — the ticket itself always lands in the canonical
admin workspace, which the reporter can't see. See services/admin_workspace.py.

It answers JSON: the modal submits with fetch and swaps itself to a confirmation
rather than navigating, so there's no page to re-render and no flash to carry.
"""

from typing import Any

from flask import Blueprint, g, jsonify, request

from services import admin_workspace
from services.auth import current_user, load_workspace


bp = Blueprint("support", __name__, url_prefix="/w/<slug>/support")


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


@bp.route("", methods=["POST"])
def create() -> Any:
    subject = (request.form.get("subject") or "").strip()
    message = (request.form.get("message") or "").strip()
    raw_tag = (request.form.get("tag_id") or "").strip()

    if not subject or not message:
        return jsonify({"error": "A subject and a message are both required."}), 400

    card = admin_workspace.create_support_ticket(
        current_user(),
        subject=subject,
        message=message,
        tag_id=int(raw_tag) if raw_tag.isdigit() else None,
        workspace=g.workspace,
    )
    if card is None:
        # No Support binder to file into. Say so rather than swallowing the
        # message and reporting success.
        return jsonify({
            "error": "Support isn't reachable from this install — "
                     "please email support@binders.app instead.",
        }), 503

    return jsonify({"ok": True})
