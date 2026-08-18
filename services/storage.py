"""Attachment storage — Backblaze B2, via its S3-compatible API (boto3).

Configure via env (see .env.example):
    STORAGE_BACKEND     "local" (default) or "b2". Controls where *new*
                        uploads land; existing attachments keep working off
                        whichever backend they were uploaded with (see
                        Attachment.storage_backend in models.py), so flipping
                        this is safe mid-flight — nothing needs a migration.
    B2_KEY_ID           required when STORAGE_BACKEND=b2 — the application
                        key ID from the B2 dashboard.
    B2_APPLICATION_KEY  required when STORAGE_BACKEND=b2 — the application
                        key itself.
    B2_BUCKET           required when STORAGE_BACKEND=b2 — bucket name.
    B2_ENDPOINT         required when STORAGE_BACKEND=b2 — the bucket's
                        S3-compatible endpoint, e.g.
                        https://s3.us-west-004.backblazeb2.com
    B2_REGION           optional — derived from B2_ENDPOINT when unset (B2's
                        S3 endpoints are always s3.<region>.backblazeb2.com).

Local attachments are streamed through the app (routes/attachments.py calls
send_file directly — that behavior is untouched by this module). B2
attachments are served by redirecting to a short-lived signed URL, so the app
never proxies the bytes: downloads go straight from B2 to the browser.
"""

from __future__ import annotations

import os


class StorageNotConfigured(RuntimeError):
    """STORAGE_BACKEND=b2 but one or more B2_* env vars are missing."""


def _region_from_endpoint(endpoint: str) -> str:
    # B2's S3-compatible endpoints look like https://s3.<region>.backblazeb2.com
    host = endpoint.split("//")[-1].split("/")[0]
    parts = host.split(".")
    if len(parts) >= 2 and parts[0] == "s3":
        return parts[1]
    raise StorageNotConfigured(
        f"Can't infer B2_REGION from B2_ENDPOINT={endpoint!r}; set B2_REGION explicitly."
    )


_client = None  # cached boto3 client — built once per process


def _b2_client():
    global _client
    if _client is not None:
        return _client
    try:
        import boto3
    except ImportError as exc:  # pragma: no cover - dependency documented in requirements.txt
        raise StorageNotConfigured(
            "STORAGE_BACKEND=b2 requires the boto3 package (pip install -r requirements.txt)."
        ) from exc

    missing = [
        name
        for name in ("B2_KEY_ID", "B2_APPLICATION_KEY", "B2_BUCKET", "B2_ENDPOINT")
        if not os.environ.get(name)
    ]
    if missing:
        raise StorageNotConfigured(
            "STORAGE_BACKEND=b2 but missing env var(s): " + ", ".join(missing)
        )
    endpoint = os.environ["B2_ENDPOINT"]
    region = os.environ.get("B2_REGION") or _region_from_endpoint(endpoint)
    _client = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=os.environ["B2_KEY_ID"],
        aws_secret_access_key=os.environ["B2_APPLICATION_KEY"],
        region_name=region,
    )
    return _client


def default_backend() -> str:
    """Which backend new uploads should use, per STORAGE_BACKEND (default "local")."""
    return os.environ.get("STORAGE_BACKEND", "local")


def b2_bucket() -> str:
    return os.environ["B2_BUCKET"]


def b2_save(fileobj, key: str) -> int:
    """Uploads a Werkzeug FileStorage to B2 under `key`. Returns its size in
    bytes (B2 doesn't hand this back from upload_fileobj, so it's measured
    from the stream before sending, same as the local path does with
    os.path.getsize after file.save())."""
    fileobj.stream.seek(0, os.SEEK_END)
    size = fileobj.stream.tell()
    fileobj.stream.seek(0)
    _b2_client().upload_fileobj(fileobj.stream, b2_bucket(), key)
    return size


def b2_delete(key: str) -> None:
    try:
        _b2_client().delete_object(Bucket=b2_bucket(), Key=key)
    except Exception:
        # Mirrors the local backend's delete: best-effort, the DB row is the
        # source of truth and a missing/already-gone object isn't fatal.
        pass


def b2_download_url(key: str, filename: str, mime: str) -> str:
    """A signed GET URL, valid for 5 minutes, that forces the browser to
    download with the original filename and content type — the bucket itself
    stays private."""
    return _b2_client().generate_presigned_url(
        "get_object",
        Params={
            "Bucket": b2_bucket(),
            "Key": key,
            "ResponseContentDisposition": f'attachment; filename="{filename}"',
            "ResponseContentType": mime,
        },
        ExpiresIn=300,
    )
