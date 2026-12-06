"""ONNX Runtime wrapper for RT-DETR exports that embed their post-processor.

Model contract (lyuwenyu RT-DETR deploy export, as shipped by ogkalu):
  inputs:  images [N, 3, 640, 640] float32 RGB, orig_target_sizes [N, 2] int64 as (width, height)
  outputs: labels [N, Q] int64, boxes [N, Q, 4] float32 xyxy in orig_target_sizes pixels, scores [N, Q]
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Literal

import numpy as np
import onnxruntime as ort
from PIL import Image

from kutoon_engine.detect.regions import Detection, RegionClass

Normalization = Literal["none", "imagenet"]

_IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


class RtDetrDetector:
    def __init__(
        self,
        model_path: Path,
        *,
        normalization: Normalization = "none",
        input_size: int = 640,
        providers: Sequence[str] = ("CPUExecutionProvider",),
        threads: int | None = None,
    ) -> None:
        options = ort.SessionOptions()
        if threads:
            options.intra_op_num_threads = threads
        options.log_severity_level = 3
        self._session = ort.InferenceSession(str(model_path), sess_options=options, providers=list(providers))
        self._fixed_batch = self._session.get_inputs()[0].shape[0] == 1
        self.normalization = normalization
        self.input_size = input_size

    def _prepare(self, image: Image.Image) -> np.ndarray:
        # The model was trained on images resized (not letterboxed) to a square.
        resized = image.convert("RGB").resize((self.input_size, self.input_size), Image.Resampling.BILINEAR)
        x = np.asarray(resized, dtype=np.float32) / 255.0
        if self.normalization == "imagenet":
            x = (x - _IMAGENET_MEAN) / _IMAGENET_STD
        return x.transpose(2, 0, 1)

    def detect(self, images: Sequence[Image.Image], min_score: float = 0.05) -> list[list[Detection]]:
        """Detections per image in that image's own pixel coordinates."""
        if not images:
            return []
        if self._fixed_batch and len(images) > 1:
            return [self.detect([im], min_score)[0] for im in images]
        batch = np.stack([self._prepare(im) for im in images]).astype(np.float32)
        sizes = np.array([im.size for im in images], dtype=np.int64)
        try:
            labels, boxes, scores = self._session.run(None, {"images": batch, "orig_target_sizes": sizes})
        except ort.capi.onnxruntime_pybind11_state.Fail:
            # Some exports declare a dynamic batch dim but reshape with a hard-coded 1 inside.
            if len(images) == 1:
                raise
            self._fixed_batch = True
            return self.detect(images, min_score)

        results: list[list[Detection]] = []
        for i, (width, height) in enumerate(sizes):
            keep = scores[i] >= min_score
            dets = []
            for label, box, score in zip(labels[i][keep], boxes[i][keep], scores[i][keep], strict=True):
                if not 0 <= int(label) <= 2:
                    continue
                x0, y0, x1, y1 = (float(v) for v in box)
                x0, x1 = max(0.0, min(x0, x1)), min(float(width), max(x0, x1))
                y0, y1 = max(0.0, min(y0, y1)), min(float(height), max(y0, y1))
                if x1 - x0 < 2 or y1 - y0 < 2:
                    continue
                dets.append(Detection(label=RegionClass(int(label)), score=float(score), box=(x0, y0, x1, y1)))
            results.append(dets)
        return results
