"""LaMa (Carve/LaMa-ONNX, fixed 512x512) on a square-ish crop around the hole."""

from __future__ import annotations

import logging
import threading
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

from kutoon_engine.inpaint.lama_dml import dml_model
from kutoon_engine.runtime.accel import CPU, DML, device_name, onnx_providers, session_options

log = logging.getLogger(__name__)

SIZE = 512


class LamaInpainter:
    def __init__(self, model_path: Path) -> None:
        self._path = model_path
        self._lock = threading.Lock()
        providers = onnx_providers()
        if providers[0] == DML:
            # On the GPU: the rewrite DirectML accepts (inpaint.lama_dml), else the CPU.
            try:
                self._open(dml_model(model_path), providers)
                return
            except Exception:
                log.exception("LaMa on DirectML unavailable; using the CPU")
        self._open(model_path, [CPU])

    def _open(self, path: Path, providers: list[str]) -> None:
        self._session = ort.InferenceSession(str(path), sess_options=session_options(providers), providers=providers)
        self.providers = self._session.get_providers()

    @property
    def device(self) -> str:
        return device_name(self.providers)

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
        feed = {"image": x.transpose(2, 0, 1)[None], "mask": m[None, None]}
        with self._lock:
            try:
                out = self._session.run(None, feed)[0][0]
            except Exception as exc:
                if self.providers[0] == CPU:
                    raise
                # The GPU refused it (driver, memory): the original model on the CPU from now on.
                log.warning("LaMa on %s failed (%s); using the CPU", self.providers[0], type(exc).__name__)
                self._open(self._path, [CPU])
                out = self._session.run(None, feed)[0][0]
        out = out.transpose(1, 2, 0)
        if out.max() <= 1.5:
            out = out * 255.0
        return cv2.resize(np.clip(out, 0, 255).astype(np.uint8), (w, h), interpolation=cv2.INTER_CUBIC)
