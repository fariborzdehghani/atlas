"""Small branding images shared through the application's own database."""

import base64
import binascii
import io
import re

from PIL import Image, UnidentifiedImageError
from sqlalchemy import select

from .config import settings
from .db import AppSetting

LOGO_KEY = "branding-logo"
MAX_LOGO_BYTES = 2 * 1024 * 1024


def valid_filename(filename):
    return isinstance(filename, str) and bool(re.fullmatch(r"[0-9a-f]{32}\.png", filename))


def valid_png(data):
    if not data or len(data) > MAX_LOGO_BYTES:
        return False
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format != "PNG" or max(image.size) > 512:
                return False
            image.verify()
        return True
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return False


def save_shared_logo(db, filename, data):
    if not valid_filename(filename) or not valid_png(data):
        raise ValueError("Invalid normalized branding image")
    row = db.get(AppSetting, LOGO_KEY) or AppSetting(key=LOGO_KEY)
    row.value = {"filename": filename, "png": base64.b64encode(data).decode("ascii")}
    db.add(row)


def shared_logo(db, filename):
    row = db.get(AppSetting, LOGO_KEY)
    value = row.value if row else {}
    encoded = value.get("png")
    if (value.get("filename") != filename or not isinstance(encoded, str)
            or len(encoded) > 4 * ((MAX_LOGO_BYTES + 2) // 3)):
        return None
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        return None
    return data if valid_png(data) else None


def share_existing_logo(db):
    """Backfill a legacy on-disk logo once on API startup, without changing it."""
    branding = db.scalar(select(AppSetting).where(AppSetting.key == "branding").with_for_update())
    filename = branding.value.get("logo") if branding else None
    if not valid_filename(filename) or shared_logo(db, filename):
        return
    path = settings.data_dir / "branding" / filename
    if not path.is_file():
        return
    with path.open("rb") as image:
        data = image.read(MAX_LOGO_BYTES + 1)
    if valid_png(data):
        save_shared_logo(db, filename, data)
        db.commit()
