"""Generative text removal for lettering drawn on the artwork (SFX, captions).

LaMa smears what it has to invent: hair strands, liquids, patterns under a big SFX come back as a
blur. FLUX.2 [klein] 4B (Apache-2.0, 4-bit MLX via mflux) redraws the window around the letters
instead; only the lettering mask is pasted back, after matching the colours to the original
around it and feathering the edge (user decision 2026-11-06 after comparing on 1_1화 #15 and
作品W1 第01话 #62/#66; idea from koharu, which offers FLUX.2 Klein for the same job).

The model is an image editor, not a mask filler: it may also change pixels outside the letters,
which is why only the mask is kept.
"""

from __future__ import annotations

import logging
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

log = logging.getLogger(__name__)

MODEL = "flux2-klein-4b-4bit"
PROMPT = (
    "Remove only the text letters (the lettering and sound-effect letters) from this manga panel and "
    "restore the artwork underneath them naturally, continuing the lines, shading and background. "
    "Do not remove or change speech bubbles, panel borders, ornaments or any other artwork, and do not "
    "move or resize anything. Keep everything else exactly the same, same style and colors."
)
#: Mean colour difference (0–255) around the letters allowed after alignment: more means the
#: model redrew the surroundings (removed a bubble, moved things) and its result is not used.
RING_LIMIT = 18.0
#: Share of the letter area left unchanged that means the model kept the letters.
KEPT_LIMIT = 0.6
#: A repaint pixel this far (RGB distance) from every main colour of the original window is
#: "invented"; more than this share of them rejects the redraw.
FOREIGN_DISTANCE = 70.0
FOREIGN_SHARE = 0.12
#: Colour difference (0–255) that marks a pixel as taken out by the redraw.
CHANGED = 40
SEED = 7  # deterministic: re-cleaning a chapter gives the same image
#: Second try when the model kept the letters: another seed and a blunter request.
RETRY_SEED = 23
RETRY_PROMPT = (
    "Erase every letter and character of text in this image (Korean letters, words, names, sound effects), "
    "whatever their color, so that no text is left. Fill the erased places with the background and artwork "
    "around them. Do not change anything else and do not move or resize anything."
)
#: Text inside a bubble or a caption box: the container stays, letters only. With PROMPT the model
#: removed a translucent caption box with its text and redrew the office behind it (1화 #87); the
#: user chose to keep such boxes (2026-11-07). Of three wordings this one kept the box's purple
#: (#87) and a white bubble white with no letters left (作品W1 ced5); "keep the pattern visible
#: through it" turned the purple box grey and tinted the white bubble blue.
CONTAINER_PROMPT = (
    "Remove the text inside this caption box or speech bubble and nothing else. The box or bubble must stay, with "
    "exactly the same fill color, brightness, opacity, gradient, border and texture as before; only the letters "
    "disappear. Do not change anything outside the letters."
)
MIN_SIDE = 384
MAX_SIDE = 1024  # larger windows are downscaled (the model works best around 512–1024)
CONTEXT = 0.8  # window = box grown by this share of its long side on every side
FEATHER = 2.0  # px, Gaussian sigma of the pasted edge
CONTAINER_GROW = 8  # px around the text box pasted whole for text in a bubble or caption box
CONTAINER_FEATHER = 6.0


#: MLX keeps freed buffers for reuse; uncapped, a chapter's redraws piled up ~30 GB of them on a
#: 48 GB Mac until the machine froze (regression set, 2026-11-07). Kept small and emptied after
#: every redraw: the next one allocates again, at no measurable cost next to the model's run.
MLX_CACHE_LIMIT = 1 << 30


def _limit_mlx_cache() -> None:
    try:
        import mlx.core as mx

        mx.set_cache_limit(MLX_CACHE_LIMIT)
    except Exception:  # older MLX or no Metal: nothing to cap
        log.debug("could not cap the MLX cache", exc_info=True)


def _clear_mlx_cache() -> None:
    try:
        import mlx.core as mx

        mx.clear_cache()
    except Exception:
        log.debug("could not clear the MLX cache", exc_info=True)


def _round16(v: float) -> int:
    return max(16, round(v / 16) * 16)


class GenerativeEraser:
    """Loads the model once; `erase` is thread-safe (one generation at a time)."""

    def __init__(self, model_dir: Path) -> None:
        from mflux.models.common.config.model_config import ModelConfig
        from mflux.models.flux2.variants.edit.flux2_klein_edit import Flux2KleinEdit

        self._model = Flux2KleinEdit(model_path=str(model_dir), model_config=ModelConfig.flux2_klein_4b())
        self._lock = threading.Lock()
        _limit_mlx_cache()

    @staticmethod
    def window(shape: tuple[int, int], box: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
        """(x0, y0, x1, y1) inside an image of `shape` (h, w): the box with context around it."""
        h, w = shape
        x0, y0, x1, y1 = box
        grow = int(max(x1 - x0, y1 - y0) * CONTEXT)
        wx0, wy0 = max(0, x0 - grow), max(0, y0 - grow)
        wx1, wy1 = min(w, x1 + grow), min(h, y1 + grow)
        # Reach the minimum size where the image allows it.
        if wx1 - wx0 < MIN_SIDE:
            extra = MIN_SIDE - (wx1 - wx0)
            wx0, wx1 = max(0, wx0 - extra // 2), min(w, wx1 + extra - extra // 2)
        if wy1 - wy0 < MIN_SIDE:
            extra = MIN_SIDE - (wy1 - wy0)
            wy0, wy1 = max(0, wy0 - extra // 2), min(h, wy1 + extra - extra // 2)
        return wx0, wy0, wx1, wy1

    def redraw(self, patch: np.ndarray, seed: int = SEED, prompt: str = PROMPT) -> np.ndarray:
        """The model's version of `patch` (RGB uint8), same size."""
        h, w = patch.shape[:2]
        scale = min(1.0, MAX_SIDE / max(h, w))
        gw, gh = _round16(w * scale), _round16(h * scale)
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "in.png"
            Image.fromarray(patch).resize((gw, gh), Image.Resampling.LANCZOS).save(src)
            with self._lock:
                try:
                    out = self._model.generate_image(seed=seed, prompt=prompt, height=gh, width=gw, image_paths=[src])
                finally:
                    _clear_mlx_cache()
        image = out.image.convert("RGB").resize((w, h), Image.Resampling.LANCZOS)
        return np.asarray(image)

    def erase(
        self,
        image: np.ndarray,
        mask: np.ndarray,
        box: tuple[int, int, int, int],
        letters: np.ndarray | None = None,
        container: bool = False,
    ) -> Erased:
        """Redraw the lettering. `mask` is the colour-based guess of the letters; what the model
        actually removed inside the box is added to it: black parts, gradients and glows the guess
        misses (1_1화 #97 꽈양, #100 펄컹, #154 credits; 2026-11-06).

        A rejected redraw still tells where the letters are (`hint`), for LaMa to use instead.
        `letters`: the strokes themselves (segmentation model), to judge whether they were removed;
        the over-reaching `mask` is still what is pasted. `container`: the text sits in a bubble or a
        caption box, which must stay (letters only)."""
        x0, y0, x1, y1 = self.window(image.shape[:2], box)
        patch = image[y0:y1, x0:x1]
        hole = mask[y0:y1, x0:x1] > 0
        strokes = letters[y0:y1, x0:x1] > 0 if letters is not None else hole
        local = (box[0] - x0, box[1] - y0, box[2] - x0, box[3] - y0)
        verdict = None
        # Text in a bubble or box: the plain request first (it keeps white bubbles white); the
        # "keep the box" request only when that one redrew the surroundings (it removed a caption box
        # with its text, 1화 #87) — asked first, it tinted plain bubbles (pink circle, 作品W1 8bed).
        tries = [(SEED, PROMPT, False)]
        if container:
            tries.append((SEED, CONTAINER_PROMPT, True))
        tries.append((RETRY_SEED, RETRY_PROMPT, False))
        whole = False
        for seed, prompt, keeps_box in tries:
            drawn = align(patch, self.redraw(patch, seed, prompt), hole)
            verdict = judge(patch, drawn, strokes, local)
            whole = keeps_box
            if verdict is None:
                break
            # Letters kept: try again. A bubble's plain request rejected for any reason: the "keep
            # the box" one next. Otherwise (surroundings redrawn) another try would not help.
            if verdict == "letters kept" or (container and prompt == PROMPT):
                continue
            break
        # (A third try that smeared the box and had the model repaint the smear never succeeded on
        # 1_1화 or 作品W1 第01话 once the strokes judged the redraws: 0 of 5, ~10 s each, and once a
        # red cloud on a title. Removed 2026-11-07.)
        hint = mask.copy()
        taken = removed(patch, drawn, local)
        hint[y0:y1, x0:x1][taken] = 255
        verdict = verdict or foreign(patch, drawn, taken, local)
        if verdict:
            log.info("generative redraw rejected (%s); LaMa instead", verdict)
            return Erased(None, None, hint if verdict != "letters kept" else None)
        drawn = match_colours(patch, drawn, hole)
        if whole:
            # The whole text area, not just the letters: the redraw's box texture (hatching seen
            # through a translucent caption box) never lines up with the original's, and pasting
            # letter shapes alone left them readable as patches of other hatching (1화 #87).
            area = np.maximum(hint, _box_area(image.shape[:2], box, CONTAINER_GROW).astype(np.uint8) * 255)
            feather = CONTAINER_FEATHER
        else:
            area, feather = hint, FEATHER
        image_out, touched = paste(image, drawn, area, (x0, y0, x1, y1), feather)
        return Erased(image_out, touched, hint)


@dataclass
class Erased:
    """`image`/`touched` when the redraw is used; `hint`: where the letters are, by the model."""

    image: np.ndarray | None
    touched: np.ndarray | None
    hint: np.ndarray | None


def _box_area(shape: tuple[int, int], box: tuple[int, int, int, int], grow: int) -> np.ndarray:
    x0, y0, x1, y1 = box
    area = np.zeros(shape, bool)
    area[max(0, y0 - grow) : y1 + grow, max(0, x0 - grow) : x1 + grow] = True
    return area


def removed(original: np.ndarray, drawn: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
    """Pixels inside the text box (a little grown) that the redraw changed clearly: the letters
    the model took out. Specks are dropped and the strokes closed and grown a little."""
    grow = max(4, round(max(box[2] - box[0], box[3] - box[1]) * 0.04))
    inside = _box_area(original.shape[:2], box, grow)
    diff = np.abs(original.astype(np.int16) - drawn.astype(np.int16)).max(axis=2)
    changed = ((diff > CHANGED) & inside).astype(np.uint8)
    changed = cv2.morphologyEx(changed, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(changed)
    floor = max(20, int(inside.sum() * 0.0005))
    keep = np.zeros_like(changed)
    for label in range(1, count):
        if stats[label, cv2.CC_STAT_AREA] >= floor:
            keep[labels == label] = 1
    keep = cv2.morphologyEx(keep, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)))
    return (cv2.dilate(keep, np.ones((3, 3), np.uint8), iterations=2) > 0) & inside


def _ring(hole: np.ndarray, width: int = 12) -> np.ndarray:
    return (cv2.dilate(hole.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=width) > 0) & ~hole


def align(original: np.ndarray, drawn: np.ndarray, hole: np.ndarray) -> np.ndarray:
    """Warp the redraw onto the original: the editor shifts and rescales the picture by a few
    pixels, and pasting a shifted redraw leaves smudges. Affine ECC on the artwork outside the
    letters; the redraw unchanged if that does not converge."""
    a = cv2.cvtColor(original, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255
    b = cv2.cvtColor(drawn, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255
    keep = (cv2.dilate(hole.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=6) == 0).astype(np.uint8)
    warp = np.eye(2, 3, dtype=np.float32)
    try:
        _, warp = cv2.findTransformECC(
            a, b, warp, cv2.MOTION_AFFINE, (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 80, 1e-5), keep, 5
        )
    except cv2.error:
        return drawn
    if np.abs(warp[:, 2]).max() > 0.08 * max(original.shape[:2]) or np.abs(warp[:, :2] - np.eye(2)).max() > 0.08:
        return drawn  # implausible warp: keep the redraw as it is (judge decides)
    h, w = original.shape[:2]
    return cv2.warpAffine(
        drawn, warp, (w, h), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REFLECT
    )


def judge(original: np.ndarray, drawn: np.ndarray, hole: np.ndarray, box: tuple[int, int, int, int]) -> str | None:
    """Why the redraw cannot be used, or None. The artwork outside the text box must still match
    the original (the model did not redraw the picture), and the letters it was shown as the
    colour-based guess must have changed (letters removed). The ring sits outside the box, not
    around the guess: parts of the letters the guess missed (removed too) would read as change."""
    diff = np.abs(original.astype(np.int16) - drawn.astype(np.int16)).max(axis=2)
    grow = max(6, round(max(box[2] - box[0], box[3] - box[1]) * 0.06))
    ring = _box_area(original.shape[:2], box, grow + 16) & ~_box_area(original.shape[:2], box, grow)
    if ring.any() and float(diff[ring].mean()) > RING_LIMIT:
        return f"surroundings changed {float(diff[ring].mean()):.1f}"
    if hole.any() and float((diff[hole] < 12).mean()) > KEPT_LIMIT:
        return "letters kept"
    return None


def foreign(original: np.ndarray, drawn: np.ndarray, area: np.ndarray, box: tuple[int, int, int, int]) -> str | None:
    """ "invented colours" when much of the repaint uses colours found nowhere around the text box
    in the original (a red blob painted over a pale title page, 1_1화 #45/#153). Only the artwork
    outside the box counts: the letters' own colours must not make a blob in them look normal."""
    outside = ~_box_area(original.shape[:2], box, 4)
    if not area.any() or outside.sum() < 200:
        return None
    sample = original[outside][:: max(1, int(outside.sum()) // 20000)].astype(np.float32)
    k = min(16, len(sample))
    _, _, palette = cv2.kmeans(
        sample, k, None, (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0), 2, cv2.KMEANS_PP_CENTERS
    )
    pixels = drawn[area].astype(np.float32)[:: max(1, int(area.sum()) // 20000)]
    nearest = np.sqrt(((pixels[:, None, :] - palette[None, :, :]) ** 2).sum(axis=2)).min(axis=1)
    share = float((nearest > FOREIGN_DISTANCE).mean())
    return f"invented colours {share:.2f}" if share > FOREIGN_SHARE else None


def match_colours(original: np.ndarray, drawn: np.ndarray, hole: np.ndarray) -> np.ndarray:
    """Shift the redraw so the artwork around the hole matches the original there: the model
    drifts the overall tone slightly, which would show as a patch where it is pasted. Only pixels
    where both agree roughly count (a line the model moved must not tint the whole patch)."""
    ring = _ring(hole)
    if ring.sum() < 50:
        return drawn
    delta = original[ring].astype(np.float32) - drawn[ring].astype(np.float32)
    close = np.abs(delta).max(axis=1) < 30
    if close.sum() < 50:
        return drawn
    offset = np.median(delta[close], axis=0)
    return np.clip(np.rint(drawn.astype(np.float32) + offset), 0, 255).astype(np.uint8)


def paste(
    image: np.ndarray,
    drawn: np.ndarray,
    mask: np.ndarray,
    window: tuple[int, int, int, int],
    feather: float = FEATHER,
) -> tuple[np.ndarray, np.ndarray]:
    """Blend `drawn` (the window's redraw) into `image` over the mask, with a soft edge just outside
    it. Returns the blended image and the mask of every pixel it touched."""
    x0, y0, x1, y1 = window
    hole = (mask[y0:y1, x0:x1] > 0).astype(np.float32)
    # Feather outward only: the lettering itself is fully replaced.
    grow = max(2, round(feather))
    soft = cv2.GaussianBlur(cv2.dilate(hole, np.ones((3, 3), np.uint8), iterations=grow), (0, 0), feather)
    alpha = np.maximum(hole, soft)[..., None]
    out = image.copy()
    region = image[y0:y1, x0:x1].astype(np.float32)
    out[y0:y1, x0:x1] = np.clip(np.rint(region * (1 - alpha) + drawn.astype(np.float32) * alpha), 0, 255).astype(
        np.uint8
    )
    touched = np.zeros(mask.shape, np.uint8)
    touched[y0:y1, x0:x1] = (alpha[..., 0] > 0.01) * 255
    return out, touched
