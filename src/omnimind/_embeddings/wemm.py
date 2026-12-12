"""Adapter for Tencent's Transformers /embed endpoint (examples/omni_server.py)."""

from __future__ import annotations

import io
import json
import os
import re
from fractions import Fraction
from urllib.parse import urlsplit

import av
import httpx
import numpy as np
from PIL import Image

from ..types import Segment
from .common import samples, segment_text, unit, wav_bytes


def _video_bytes(segment: Segment) -> bytes:
    """Build a small ordered MP4 in memory, preserving the length of the sampled shot."""
    frames = segment.frames
    if segment.start is not None and segment.end is not None:
        duration = segment.end - segment.start
    elif segment.audio is not None:
        duration = len(segment.audio) / 16000
    else:
        duration = len(frames) / 2
    if not 0 < duration <= 30 or not 1 <= len(frames) <= 64:
        raise ValueError("Invalid sampled video segment")
    if len(frames) == 1:
        frames *= 2
    rate = Fraction(min(60.0, len(frames) / duration)).limit_denominator(1000)
    with io.BytesIO() as output:
        with av.open(output, mode="w", format="mp4") as container:
            stream = container.add_stream("mpeg4", rate=rate)
            codec = stream.codec_context
            codec.pix_fmt = "yuv420p"
            for i, image in enumerate(frames):
                with Image.open(io.BytesIO(image)) as source:
                    if source.width * source.height > 4_000_000:
                        raise ValueError("A sampled video frame exceeds 4 megapixels")
                    if not i:
                        codec.width = max(16, source.width // 2 * 2)
                        codec.height = max(16, source.height // 2 * 2)
                    frame = av.VideoFrame.from_image(
                        source.convert("RGB").resize((codec.width, codec.height))
                    )
                    frame.pts = i
                    for packet in stream.encode(frame):
                        container.mux(packet)
            for packet in stream.encode():
                container.mux(packet)
        return output.getvalue()


class WeMMEncoder:
    """One configured checkpoint for all data. Fuse aligned features on the unit sphere."""

    def __init__(self) -> None:
        self._url = os.getenv("OMNIMIND_WEMM_URL", "http://127.0.0.1:8000/embed")
        endpoint = urlsplit(self._url)
        if (
            not endpoint.hostname
            or endpoint.username is not None
            or endpoint.query
            or endpoint.fragment
            or endpoint.scheme not in ("http", "https")
        ):
            raise ValueError(
                "OMNIMIND_WEMM_URL must be a full HTTP(S) endpoint without credentials"
            )
        if endpoint.scheme == "http" and endpoint.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("Use HTTPS for a non-loopback WeMM server")
        self._token = os.getenv("OMNIMIND_WEMM_TOKEN")
        model = os.getenv("OMNIMIND_WEMM_MODEL", "tencent/WeMM-Embedding-Omni-3B")
        if not re.fullmatch(r"[\w./@-]{1,160}", model):
            raise ValueError("Invalid OMNIMIND_WEMM_MODEL identifier")
        self._dims = int(os.getenv("OMNIMIND_WEMM_DIMENSIONS", "1024"))
        if not 1 <= self._dims <= 4096:
            raise ValueError("OMNIMIND_WEMM_DIMENSIONS must be in 1..4096")
        self.name = f"wemm-v1:{model}:{self._dims}"

    def _request(
        self,
        client: httpx.Client,
        *,
        text: str = "",
        image: bytes | None = None,
        audio: np.ndarray | None = None,
        video: bytes | None = None,
    ) -> np.ndarray:
        data = {"dimensions": str(self._dims)}
        files: dict[str, tuple[str, bytes, str]] = {}
        if text:
            data["text"] = text
        if image is not None:
            with Image.open(io.BytesIO(image)) as im:
                if im.format not in {"PNG", "JPEG"}:
                    raise ValueError("Expected a JPEG or PNG segment image")
                ext = im.format.lower()
            files["image"] = (f"image.{ext}", image, f"image/{ext}")
        if audio is not None:
            files["audio"] = ("audio.wav", wav_bytes(audio), "audio/wav")
        if video is not None:
            # WeMM accepts a separate soundtrack alongside a silent MP4 in one request.
            files["video"] = ("shot.mp4", video, "video/mp4")

        # Never reflect the server body, URL, credentials or uploaded data in errors.
        try:
            with client.stream("POST", self._url, data=data, files=files) as response:
                if response.status_code != 200:
                    raise RuntimeError(f"WeMM /embed returned HTTP {response.status_code}")
                raw = bytearray()
                for piece in response.iter_bytes(chunk_size=32768):
                    raw.extend(piece)
                    if len(raw) > 512 * 1024:
                        raise RuntimeError("WeMM embedding response too large")
        except httpx.HTTPError:
            raise RuntimeError("WeMM /embed request failed") from None
        try:
            values = json.loads(raw)["embedding"]
            if (
                not isinstance(values, list)
                or len(values) != self._dims
                or not all(type(item) in {int, float} for item in values)
            ):
                raise ValueError
            vector = np.array(values, dtype=np.float64)
            norm = np.linalg.norm(vector)
            if not np.isfinite(norm) or norm < 1e-12:
                raise ValueError
            return vector / norm
        except (TypeError, KeyError, ValueError, OverflowError, RecursionError):
            raise RuntimeError("Invalid WeMM embedding or dimensions") from None

    def encode(self, segments: list[Segment]) -> np.ndarray:
        headers = {"Authorization": f"Bearer {self._token}"} if self._token else {}
        output = np.zeros((len(segments), self._dims), dtype=np.float32)
        # The reference service serializes inference. Reuse a connection within each batch.
        with httpx.Client(
            headers=headers, timeout=httpx.Timeout(300, connect=10), trust_env=False
        ) as client:
            for row, segment in enumerate(segments):
                parts: list[np.ndarray] = []
                if text := segment_text(segment):
                    parts.append(self._request(client, text=text))
                if segment.frames:
                    parts.append(
                        self._request(client, video=_video_bytes(segment), audio=segment.audio)
                    )
                else:
                    if segment.image is not None:
                        parts.append(self._request(client, image=segment.image))
                    if segment.audio is not None:
                        signal = samples(segment.audio)
                        if not parts or np.max(np.abs(signal)) > 1e-5:
                            parts.append(self._request(client, audio=signal))
                if not parts:
                    raise ValueError("Provide text, an image, or an audio waveform")
                output[row] = unit(np.sum(parts, axis=0))
        return output
