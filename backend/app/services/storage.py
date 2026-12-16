"""Image validation and Supabase Storage (private buckets + signed URLs)."""
import logging
import uuid

from fastapi import HTTPException, UploadFile

logger = logging.getLogger(__name__)

COMPLAINT_BUCKET = "complaint-images"
EVIDENCE_BUCKET = "incident-evidence"
MAX_IMAGE_BYTES = 5 * 1024 * 1024
SIGNED_URL_SECONDS = 3600


def _detect_type(data: bytes) -> tuple[str, str] | None:
    """Look at the file's first bytes. The browser-supplied content type can lie."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp"
    return None


def read_image(upload: UploadFile | None) -> tuple[bytes, str, str] | None:
    """Returns (bytes, content_type, extension), or None when no file was sent."""
    if upload is None or not upload.filename:
        return None
    data = upload.file.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "Image is too large (maximum 5 MB)")
    detected = _detect_type(data)
    if detected is None:
        raise HTTPException(422, "Only JPEG, PNG or WEBP images are allowed")
    return data, detected[0], detected[1]


def upload_image(db, bucket: str, folder: str, image: tuple[bytes, str, str]) -> str:
    data, content_type, ext = image
    path = f"{folder}/{uuid.uuid4().hex}.{ext}"
    db.storage.from_(bucket).upload(path, data, {"content-type": content_type})
    return path


def remove_image(db, bucket: str, path: str) -> None:
    try:
        db.storage.from_(bucket).remove([path])
    except Exception:
        logger.exception("Could not remove orphaned file %s/%s", bucket, path)


def signed_url(db, bucket: str, path: str) -> str | None:
    try:
        result = db.storage.from_(bucket).create_signed_url(path, SIGNED_URL_SECONDS)
        return result.get("signedURL") or result.get("signedUrl")
    except Exception:
        logger.exception("Could not sign %s/%s", bucket, path)
        return None
