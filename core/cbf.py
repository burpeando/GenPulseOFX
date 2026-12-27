# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""CBF1 frame files exchanged with the OFX plugin.

Layout (little endian):
  "CBF1" | uint32 width | uint32 height | uint32 channels=4 | float32 RGBA
  rows are TOP-TO-BOTTOM (ComfyUI order).
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass
from pathlib import Path

MAGIC = b"CBF1"
HEADER = struct.Struct("<4sIII")


@dataclass
class Frame:
    width: int
    height: int
    rgba: list[float]  # interleaved, top-to-bottom

    def valid(self) -> bool:
        return (
            self.width > 0
            and self.height > 0
            and len(self.rgba) == self.width * self.height * 4
        )


def read_frame(path: Path) -> Frame | None:
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    if len(data) < HEADER.size:
        return None
    magic, width, height, channels = HEADER.unpack_from(data)
    if magic != MAGIC or channels != 4:
        return None
    if width == 0 or height == 0 or width > 65536 or height > 65536:
        return None
    count = width * height * 4
    payload = data[HEADER.size :]
    expected = count * 4
    if len(payload) < expected:
        return None
    rgba = list(struct.unpack_from("<" + "f" * count, payload, 0))
    return Frame(width, height, rgba)


def write_frame_atomic(path: Path, frame: Frame) -> bool:
    if not frame.valid():
        return False
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    count = frame.width * frame.height * 4
    blob = HEADER.pack(MAGIC, frame.width, frame.height, 4)
    blob += struct.pack("<" + "f" * count, *frame.rgba)
    try:
        tmp.write_bytes(blob)
        os.replace(tmp, path)
        return True
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def read_cbf_rgba(path: Path):
    """Return a contiguous float32 array of shape (height, width, 4), or None."""
    try:
        import numpy as np
    except ImportError:
        return None
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    if len(data) < HEADER.size:
        return None
    magic, width, height, channels = HEADER.unpack_from(data)
    if magic != MAGIC or channels != 4:
        return None
    if width == 0 or height == 0 or width > 65536 or height > 65536:
        return None
    count = width * height * 4
    payload = data[HEADER.size :]
    if len(payload) < count * 4:
        return None
    rgba = np.frombuffer(payload, dtype="<f4", count=count).reshape(height, width, 4)
    return np.ascontiguousarray(rgba)


def write_rgba_exr(path: Path, rgba, *, uncompressed: bool = False) -> bool:
    """Write a float32 EXR from an array of shape (height, width, 4)."""
    try:
        import numpy as np
        import OpenEXR
        import Imath
    except ImportError:
        return False
    array = np.ascontiguousarray(rgba, dtype=np.float32)
    if array.ndim != 3 or array.shape[2] != 4:
        return False
    height, width = int(array.shape[0]), int(array.shape[1])
    if width <= 0 or height <= 0:
        return False
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pt = Imath.PixelType(Imath.PixelType.FLOAT)
    header = OpenEXR.Header(width, height)
    try:
        kind = Imath.Compression.NO_COMPRESSION if uncompressed else Imath.Compression.ZIP_COMPRESSION
        header["compression"] = Imath.Compression(kind)
    except Exception:
        try:
            header["compression"] = OpenEXR.NO_COMPRESSION if uncompressed else OpenEXR.ZIP_COMPRESSION
        except Exception:
            pass
    header["channels"] = {ch: Imath.Channel(pt) for ch in "RGBA"}
    try:
        out = OpenEXR.OutputFile(str(path), header)
        out.writePixels(
            {
                "R": array[:, :, 0].tobytes(),
                "G": array[:, :, 1].tobytes(),
                "B": array[:, :, 2].tobytes(),
                "A": array[:, :, 3].tobytes(),
            }
        )
        out.close()
        return True
    except OSError:
        return False


def write_cbf_rgba(path: Path, rgba) -> bool:
    """Atomic CBF from an array of shape (height, width, 4)."""
    try:
        import numpy as np
    except ImportError:
        return False
    array = np.ascontiguousarray(rgba, dtype="<f4")
    if array.ndim != 3 or array.shape[2] != 4:
        return False
    height, width = int(array.shape[0]), int(array.shape[1])
    if width <= 0 or height <= 0:
        return False
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    blob = HEADER.pack(MAGIC, width, height, 4) + array.tobytes()
    try:
        tmp.write_bytes(blob)
        os.replace(tmp, path)
        return True
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def exr_size(path: Path) -> tuple[int, int] | None:
    try:
        import OpenEXR
    except ImportError:
        return None
    try:
        exr = OpenEXR.InputFile(str(path))
    except OSError:
        return None
    try:
        dw = exr.header()["dataWindow"]
        width = int(dw.max.x - dw.min.x + 1)
        height = int(dw.max.y - dw.min.y + 1)
    except Exception:
        return None
    if width <= 0 or height <= 0 or width > 65536 or height > 65536:
        return None
    return width, height


def read_exr_rgba(path: Path):
    """Float32 RGBA array matching the EXR data window, or None."""
    try:
        import Imath
        import numpy as np
        import OpenEXR
    except ImportError:
        return None
    try:
        exr = OpenEXR.InputFile(str(path))
    except OSError:
        return None
    size = exr_size(path)
    if size is None:
        return None
    width, height = size
    pt = Imath.PixelType(Imath.PixelType.FLOAT)
    try:
        raw = {ch: np.frombuffer(exr.channel(ch, pt), dtype=np.float32) for ch in "RGBA"}
    except Exception:
        try:
            raw = {ch: np.frombuffer(exr.channel(ch, pt), dtype=np.float32) for ch in "RGB"}
        except Exception:
            return None
        raw["A"] = np.ones(width * height, dtype=np.float32)
    rgba = np.zeros((height, width, 4), dtype=np.float32)
    for index, ch in enumerate("RGBA"):
        rgba[:, :, index] = raw[ch].reshape(height, width)
    return np.ascontiguousarray(rgba)


def exr_to_cbf(exr_path: Path, cbf_path: Path) -> bool:
    rgba = read_exr_rgba(exr_path)
    if rgba is None:
        return False
    return write_cbf_rgba(cbf_path, rgba)


def frame_to_exr_file(path: Path, frame: Frame) -> bool:
    if not frame.valid():
        return False
    try:
        import numpy as np
    except ImportError:
        return False
    rgba = np.asarray(frame.rgba, dtype=np.float32).reshape(frame.height, frame.width, 4)
    return write_rgba_exr(path, rgba)


def frame_to_exr_bytes(frame: Frame) -> bytes:
    import tempfile

    if not frame.valid():
        raise ValueError("invalid frame")
    with tempfile.NamedTemporaryFile(suffix=".exr", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        if not frame_to_exr_file(tmp_path, frame):
            raise ValueError("EXR encode failed (install OpenEXR and numpy)")
        return tmp_path.read_bytes()
    finally:
        tmp_path.unlink(missing_ok=True)


def frame_to_upload_bytes(frame: Frame, upload_format: str) -> tuple[bytes, str, str]:
    fmt = (upload_format or "exr").lower()
    if fmt == "png8":
        return frame_to_png_bytes(frame), "png", "image/png"
    if fmt != "exr":
        raise ValueError(f"unsupported upload_format {upload_format!r}")
    return frame_to_exr_bytes(frame), "exr", "image/vnd.openexr"


def frame_to_png_bytes(frame: Frame) -> bytes:
    from PIL import Image

    if not frame.valid():
        raise ValueError("invalid frame")
    pixels = bytes(max(0, min(255, int(round(v * 255.0)))) for v in frame.rgba)
    image = Image.frombytes("RGBA", (frame.width, frame.height), pixels)
    from io import BytesIO

    buf = BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def read_exr_file(path: Path) -> Frame | None:
    path = Path(path)
    try:
        import Imath
        import numpy as np
        import OpenEXR
    except ImportError:
        return None
    try:
        exr = OpenEXR.InputFile(str(path))
    except OSError:
        return None
    header = exr.header()
    dw = header["dataWindow"]
    w = dw.max.x - dw.min.x + 1
    h = dw.max.y - dw.min.y + 1
    if w <= 0 or h <= 0 or w > 65536 or h > 65536:
        return None
    pt = Imath.PixelType(Imath.PixelType.FLOAT)
    channels = ("R", "G", "B", "A")
    try:
        raw = {ch: np.frombuffer(exr.channel(ch, pt), dtype=np.float32) for ch in "RGBA"}
    except Exception:
        rgb = {ch: np.frombuffer(exr.channel(ch, pt), dtype=np.float32) for ch in "RGB"}
        raw = dict(rgb)
        raw["A"] = np.ones(w * h, dtype=np.float32)
    rgba = np.zeros((h, w, 4), dtype=np.float32)
    for index, ch in enumerate(channels):
        rgba[:, :, index] = raw[ch].reshape(h, w)
    return Frame(int(w), int(h), rgba.reshape(-1).tolist())


def png_bytes_to_frame(data: bytes) -> Frame:
    from io import BytesIO

    from PIL import Image

    image = Image.open(BytesIO(data)).convert("RGBA")
    width, height = image.size
    raw = image.tobytes()
    rgba = [b / 255.0 for b in raw]
    return Frame(width, height, rgba)
