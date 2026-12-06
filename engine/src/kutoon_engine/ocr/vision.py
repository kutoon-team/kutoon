"""Apple Vision text recognition (macOS only) via PyObjC."""

from __future__ import annotations

import io
import sys
import threading
from typing import Protocol

from PIL import Image

from kutoon_engine.ocr.text import OcrLine

ENGINE_NAME = "apple-vision"


class Recognizer(Protocol):
    name: str

    def recognize(self, image: Image.Image) -> list[OcrLine]: ...


class VisionUnavailable(RuntimeError):
    pass


class VisionRecognizer:
    name = ENGINE_NAME

    def __init__(self, languages: tuple[str, ...] = ("ko-KR",)) -> None:
        if sys.platform != "darwin":
            raise VisionUnavailable("Apple Vision requires macOS")
        try:
            import Vision  # noqa: F401
            from Foundation import NSData  # noqa: F401
        except ImportError as exc:  # pragma: no cover - dependency missing
            raise VisionUnavailable(f"PyObjC Vision bindings missing: {exc}") from None
        self.languages = list(languages)
        self._lock = threading.Lock()  # keep Vision requests serialized; it parallelizes internally

    def recognize(self, image: Image.Image) -> list[OcrLine]:
        import Vision
        from Foundation import NSData

        buf = io.BytesIO()
        image.convert("RGB").save(buf, format="PNG")
        data = buf.getvalue()
        with self._lock:
            handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(
                NSData.dataWithBytes_length_(data, len(data)), None
            )
            request = Vision.VNRecognizeTextRequest.alloc().init()
            request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
            request.setRecognitionLanguages_(self.languages)
            # Off on purpose: correction deletes profanity, rewrites moans and mangles ellipses.
            request.setUsesLanguageCorrection_(False)
            ok, _error = handler.performRequests_error_([request], None)
            if not ok:
                return []
            lines = []
            for observation in request.results() or []:
                candidate = observation.topCandidates_(1)[0]
                box = observation.boundingBox()  # normalized, origin bottom-left
                lines.append(
                    OcrLine(
                        text=str(candidate.string()),
                        confidence=float(candidate.confidence()),
                        top=1.0 - (box.origin.y + box.size.height),
                        left=box.origin.x,
                    )
                )
            return lines
