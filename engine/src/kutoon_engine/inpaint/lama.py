"""LaMa (Carve/LaMa-ONNX, fixed 512x512) on a square-ish crop around the hole."""

from __future__ import annotations

import threading
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

SIZE = 512


class LamaInpainter:
    def __init__(self, model_path: Path) -> None:
        options = ort.SessionOptions()
        options.log_severity_level = 3
        self._session = ort.InferenceSession(str(model_path), sess_options=options, providers=["CPUExecutionProvider"])
        self._lock = threading.Lock()

    def inpaint(self, image: np.ndarray, mask: np.ndarray) -> np.ndarray:
        """Inpaint an RGB uint8 crop; only masked pixels change in the returned copy."""
        repaired = self.predict(image, mask)
        result = image.copy()
        result[mask > 0] = repaired[mask > 0]  # paste back with the full-resolution mask
        return result

    def predict(self, image: np.ndarray, mask: np.ndarray) -> np.ndarray:
        """LaMa's picture of the whole crop at its size (around the hole too, where it can be
        compared with the original to correct its colour drift: `blend.seamless`)."""
        h, w = image.shape[:2]
        x = cv2.resize(image, (SIZE, SIZE), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
        # Resize the 0/255 mask first, binarize after: thin strokes survive downscaling.
        m = (cv2.resize(mask, (SIZE, SIZE), interpolation=cv2.INTER_LINEAR) > 0).astype(np.float32)
        with self._lock:
            out = self._session.run(None, {"image": x.transpose(2, 0, 1)[None], "mask": m[None, None]})[0][0]
        out = out.transpose(1, 2, 0)
        if out.max() <= 1.5:
            out = out * 255.0
        return cv2.resize(np.clip(out, 0, 255).astype(np.uint8), (w, h), interpolation=cv2.INTER_CUBIC)
