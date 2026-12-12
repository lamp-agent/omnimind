"""The research control is optional. No test downloads weights."""

import io
import os

import numpy as np
import pytest
from PIL import Image

from benchmarks.clip_baseline import _is_photo, make_encoder
from omnimind.types import Segment


def test_clip_snapshot_is_local_and_pinned(monkeypatch, tmp_path):
    monkeypatch.delenv("OMNIMIND_CLIP_PATH", raising=False)
    with pytest.raises(ValueError, match="OMNIMIND_CLIP_PATH"):
        make_encoder()
    monkeypatch.setenv("OMNIMIND_CLIP_PATH", str(tmp_path))
    with pytest.raises(ValueError, match="Missing pytorch_model.bin"):
        make_encoder()
    (tmp_path / "pytorch_model.bin").write_bytes(b"wrong weights")
    with pytest.raises(ValueError, match="SHA256"):
        make_encoder()


def test_clip_control_rejects_mixed_inputs():
    assert _is_photo(Segment(image=b"rgb"))
    assert not _is_photo(Segment(text="a caption"))
    for invalid in [
        Segment(),
        Segment(text="caption", image=b"image"),
        Segment(audio=np.ones(16), text="sound"),
        Segment(frames=(b"frame",), image=b"preview"),
    ]:
        with pytest.raises(ValueError, match="single image"):
            _is_photo(invalid)


@pytest.mark.skipif(
    not os.getenv("OMNIMIND_CLIP_TEST_PATH"), reason="Requires the pinned CLIP snapshot"
)
def test_clip_real_cpu_encodes_caption_and_image(monkeypatch):
    monkeypatch.setenv("OMNIMIND_CLIP_PATH", os.environ["OMNIMIND_CLIP_TEST_PATH"])
    monkeypatch.setenv("OMNIMIND_CLIP_DEVICE", "cpu")
    monkeypatch.setenv("OMNIMIND_CLIP_DTYPE", "float32")
    monkeypatch.setenv("OMNIMIND_CLIP_BATCH_SIZE", "1")
    encoder = make_encoder()
    pixels = io.BytesIO()
    Image.new("RGB", (224, 224), "red").save(pixels, format="PNG")
    caption = "a solid red square"
    matrix = encoder.encode(
        [
            Segment(text=caption),
            Segment(text="a white horse on green grass"),
            Segment(image=pixels.getvalue(), modality="image"),
            Segment(text=caption, meta={"is_query": True}),
        ]
    )
    assert matrix.shape == (4, 512) and matrix.dtype == np.float32
    np.testing.assert_allclose(np.linalg.norm(matrix, axis=1), 1.0, atol=1e-5)
    np.testing.assert_allclose(matrix[0], matrix[3], atol=1e-5)
    assert matrix[0] @ matrix[2] > matrix[1] @ matrix[2]
    assert encoder.encode([]).shape == (0, 512)
