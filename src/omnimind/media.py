"""Local, source-anchored media ingestion.

Consume the iterator completely before committing a file. A parser may reject a late
page, frame or oversized stream even if prior segments were valid.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

from ._media.av import AUDIO, VIDEO, audio_clip, read_av
from ._media.common import Limits, MediaError
from ._media.documents import read_image, read_office, read_pdf
from ._media.text import read_text
from .types import Segment

__all__ = [
    "SUPPORTED_EXTENSIONS",
    "Limits",
    "MediaError",
    "audio_clip",
    "extract",
    "modality_for",
]

_TEXT = frozenset(
    ".txt .md .markdown .mdx .rst .log .json .jsonl .yaml .yml .csv .tsv .html .htm .xml "
    ".vtt .srt .tex .py .js .jsx .ts .tsx .go .rs .java .cpp .c .h .cs .sh .sql .toml".split()
)
_IMAGE = frozenset(".jpg .jpeg .png .webp .gif .bmp .tif .tiff .avif".split())
_OFFICE = frozenset({".docx", ".pptx", ".xlsx"})
_READERS = {
    ext: (modality, reader)
    for extensions, modality, reader in (
        (_TEXT, "text", read_text),
        (_IMAGE, "image", read_image),
        (_OFFICE, "text", read_office),
        ((".pdf",), "pdf", read_pdf),
        (AUDIO, "audio", read_av),
        (VIDEO, "video", read_av),
    )
    for ext in extensions
}
SUPPORTED_EXTENSIONS = frozenset(_READERS)


def modality_for(path: Path | str) -> str:
    """Return the container's default kind. Individual segments may be more specific."""
    try:
        return _READERS[Path(path).suffix.lower()][0]
    except KeyError:
        raise MediaError("Unsupported file extension") from None


def extract(
    path: Path, *, limits: Limits = Limits(), rgb_images: bool = False
) -> Iterator[Segment]:
    """Yield bounded evidence segments, preserving source offsets and media timing."""
    path = Path(path)
    modality = modality_for(path)
    if not path.is_file() or path.is_symlink():
        raise MediaError("Expected a local regular file")
    if not 0 < path.stat().st_size <= limits.file_bytes:
        raise MediaError("File is empty or exceeds byte budget")
    reader = _READERS[path.suffix.lower()][1]
    count = chars = 0
    try:
        stream = (
            read_image(path, limits, rgb_images=True)
            if modality == "image" and rgb_images
            else reader(path, limits)
        )
        with closing(stream) as segments:
            for segment in segments:
                count += 1
                chars += len(segment.text)
                if count > limits.segments or chars > limits.text_chars:
                    raise MediaError("Extracted content exceeds budget")
                yield segment
        if not count:
            raise MediaError("No indexable content")
    except (MediaError, MemoryError):
        raise
    except Exception as exc:
        # Parser messages can contain local file paths or sensitive source bytes.
        raise MediaError(f"Cannot decode {modality} file") from exc
