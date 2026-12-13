"""Shared reader limits and image handling."""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageOps


class MediaError(ValueError):
    """An unsupported, invalid, empty, or over-budget document."""


@dataclass(frozen=True, slots=True)
class Limits:
    """Per-file fail-closed budgets, independent of HTTP or repository quotas."""

    file_bytes: int = 4 * 1024**3
    text_bytes: int = 16 * 1024**2
    text_chars: int = 24_000_000
    pixels: int = 48_000_000
    preview_edge: int = 1280
    pages: int = 2000
    archive_entries: int = 5000
    archive_bytes: int = 128 * 1024**2
    rows: int = 100_000
    seconds: int = 6 * 3600
    frames: int = 2_000_000
    segments: int = 20_000


def check_size(width: int, height: int, limits: Limits) -> None:
    if min(width, height) < 1 or width * height > limits.pixels or max(width, height) > 65535:
        raise MediaError("Image dimensions outside the allowed range")


def raster(image: Image.Image, limits: Limits) -> Image.Image:
    """Bound dimensions, respect orientation and composite alpha onto white."""
    check_size(*image.size, limits)
    image.thumbnail((limits.preview_edge, limits.preview_edge), Image.Resampling.LANCZOS)
    image = ImageOps.exif_transpose(image)
    if "A" in image.getbands() or "transparency" in image.info:
        rgba = image.convert("RGBA")
        bg = Image.new("RGB", rgba.size, "white")
        bg.paste(rgba, mask=rgba.getchannel("A"))
        image = bg
    return image.convert("RGB")


def preview(image: Image.Image) -> bytes:
    buf = BytesIO()
    image.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def rgb_bytes(image: Image.Image) -> bytes:
    """Use a metadata-free PPM in memory for local inference."""
    buf = BytesIO()
    image.save(buf, format="PPM")
    return buf.getvalue()


def jpeg(image: Image.Image, limits: Limits) -> bytes:
    return preview(raster(image, limits))
