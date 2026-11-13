"""3D-motion stills: a small local depth model (Depth Anything V2 Small, Apache 2.0) estimates how near each part
of a photo is, and the camera then seems to move through the scene: near things grow and drift faster than far
ones. Runs on the CPU; free.

The motion is a function of the zoom value only, so consecutive shots of one picture (which share one zoom run,
see render.zoom_plan) continue the same move without a jump."""
from __future__ import annotations

import hashlib
import os
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np

from ..config import ROOT

# Downloaded by hand (README): huggingface.co/onnx-community/depth-anything-v2-small, file onnx/model.onnx.
DEPTH_MODEL = ROOT / "models" / "depth" / "depth_anything_v2_small.onnx"
NEAR_GAIN = 1.3     # how much faster than the background the nearest things grow while zooming
DRIFT = 0.12        # sideways drift of near things, as a share of the frame width per unit of zoom
MEAN, STD = np.array([0.485, 0.456, 0.406], np.float32), np.array([0.229, 0.224, 0.225], np.float32)


def available() -> bool:
    try:
        import cv2  # noqa: F401
        import onnxruntime  # noqa: F401
    except ImportError:
        return False
    return DEPTH_MODEL.exists()


@lru_cache(maxsize=1)
def _session():
    import onnxruntime as ort
    return ort.InferenceSession(str(DEPTH_MODEL), providers=["CPUExecutionProvider"])


def depth_map(rgb: np.ndarray) -> np.ndarray:
    """Relative depth for an RGB image, 0 = far, 1 = near, smoothed so the warp doesn't tear at edges."""
    import cv2
    h, w = rgb.shape[:2]
    sw, sh = 518, max(14, round(518 * h / w / 14) * 14)   # the model works on multiples of 14 pixels
    x = (cv2.resize(rgb, (sw, sh), interpolation=cv2.INTER_AREA).astype(np.float32) / 255 - MEAN) / STD
    out = _session().run(None, {"pixel_values": x.transpose(2, 0, 1)[None]})[0][0]
    d = cv2.resize(out.astype(np.float32), (w, h), interpolation=cv2.INTER_CUBIC)
    lo, hi = np.percentile(d, 2), np.percentile(d, 98)
    d = np.clip((d - lo) / max(hi - lo, 1e-6), 0, 1)
    return cv2.GaussianBlur(d, (0, 0), sigmaX=w / 160)


def cached_depth(image: Path, cache_dir: Path) -> np.ndarray:
    """depth_map at the image's size, cached per image content (repeated stills and re-renders don't recompute).
    Stored at 480 px wide: a depth map is smooth, so ~0.25 MB per still instead of ~4 MB."""
    import cv2
    from PIL import Image
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / f"{hashlib.md5(image.read_bytes()).hexdigest()[:16]}.npy"
    with Image.open(image) as im:
        rgb = np.asarray(im.convert("RGB"))
    h, w = rgb.shape[:2]
    if path.exists():
        small = np.load(path).astype(np.float32)
    else:
        d = depth_map(rgb)
        small = cv2.resize(d, (480, max(1, round(480 * h / w))), interpolation=cv2.INTER_AREA)
        tmp = path.with_name(f"{path.stem}.{os.getpid()}.{threading.get_ident()}.tmp.npy")   # shots render in parallel
        np.save(tmp, small.astype(np.float16))
        tmp.replace(path)
    return cv2.resize(small, (w, h), interpolation=cv2.INTER_CUBIC)


def frames(rgb: np.ndarray, depth: np.ndarray, z0: float, z1: float, n: int, drift: int):
    """`n` RGB frames moving from zoom z0 to z1 (1.0 = no zoom). `drift` is +1 or -1: the sideways direction."""
    import cv2
    h, w = rgb.shape[:2]
    depth = depth.astype(np.float32)
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    cx, cy = (w - 1) / 2, (h - 1) / 2
    near_scale = 0.35 + NEAR_GAIN * depth          # far grows a little, near a lot
    near_drift = drift * DRIFT * w * (depth - 0.3)  # near drifts sideways, far barely moves
    for f in range(n):
        g = abs(z0 + (z1 - z0) * f / max(n - 1, 1) - 1)   # zoom amount, 0 .. ~0.08
        s = 1 + g * near_scale
        map_x = cx + (xs - cx) / s - g * near_drift
        map_y = cy + (ys - cy) / s
        yield cv2.remap(rgb, map_x, map_y, interpolation=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
