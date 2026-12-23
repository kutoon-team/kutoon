"""Apply create / update / delete operations from the review editor.

Rules:
- boxes are normalized and clamped to the strip;
- a bubble needs a bubble box or a text box; text and SFX need a text box
  (switching bubble -> text/sfx moves the bubble box into the text box if needed);
- any geometry or kind change marks an auto region `edited`, so re-detection keeps it;
- setting `source_text` marks the region `text_edited`, so OCR never overwrites it;
- turning a region into SFX clears its `sfx_hint` (the suggestion was accepted);
- deleting an auto region remembers its box in `suppressed` so re-detection does not bring it back;
  re-creating it (undo) forgets that suppression again;
- the region list is re-sorted into reading order after every batch;
- a turned or distorted box (`quad`) belongs to the region's outer box (the bubble's for a bubble),
  which is kept its bounding rectangle: moving or resizing that box carries the quad along, and a
  kind change that switches to the other box drops it.
"""

from __future__ import annotations

from kutoon_engine.review.geometry import (
    map_quad,
    normalize_box,
    normalize_quad,
    outer_box,
    outer_key,
    quad_bounds,
    reading_order,
)
from kutoon_engine.schemas import (
    ChapterRegions,
    RegionCreate,
    RegionDelete,
    RegionKind,
    RegionOp,
    RegionOrigin,
    RegionUpdate,
    ReviewRegion,
)


class EditError(ValueError):
    pass


def _validate(region: ReviewRegion) -> None:
    if region.kind is RegionKind.BUBBLE:
        if region.bubble_box is None and region.text_box is None:
            raise EditError(f"bubble {region.id} needs a bubble box or a text box")
    elif region.text_box is None:
        raise EditError(f"{region.kind.value} region {region.id} needs a text box")


def _normalized(region: ReviewRegion, width: float, height: float) -> ReviewRegion:
    try:
        bubble = normalize_box(region.bubble_box, width, height) if region.bubble_box else None
        text = normalize_box(region.text_box, width, height) if region.text_box else None
        quad = normalize_quad(region.quad, width, height) if region.quad else None
    except ValueError as exc:
        raise EditError(str(exc)) from None
    if region.kind is not RegionKind.BUBBLE:
        bubble = None
    out = region.model_copy(update={"bubble_box": bubble, "text_box": text, "quad": quad})
    if quad is not None:
        out = out.model_copy(update={outer_key(out): [round(v, 1) for v in quad_bounds(quad)]})
    return out


def _same_box(a: list[float], b: list[float]) -> bool:
    return all(abs(x - y) < 0.5 for x, y in zip(a, b, strict=True))


def _update(region: ReviewRegion, op: RegionUpdate) -> ReviewRegion:
    changes: dict = {}
    geometry_changed = False
    if op.kind is not None and op.kind is not region.kind:
        changes["kind"] = op.kind
        geometry_changed = True
        if op.kind is not RegionKind.BUBBLE and region.text_box is None and op.text_box is None:
            changes["text_box"] = region.bubble_box
    if op.bubble_box is not None or op.clear_bubble_box:
        changes["bubble_box"] = None if op.clear_bubble_box else op.bubble_box
        geometry_changed = True
    if op.text_box is not None or op.clear_text_box:
        changes["text_box"] = None if op.clear_text_box else op.text_box
        geometry_changed = True
    if op.review is not None:
        changes["review"] = op.review
    if op.source_text is not None:
        changes["source_text"] = op.source_text.strip() or None
        changes["text_edited"] = True
    if op.sfx_hint is not None:
        changes["sfx_hint"] = op.sfx_hint
        if not op.sfx_hint:
            changes["sfx_hint_reason"] = None
    if op.draft_text is not None:
        changes["draft_text"] = op.draft_text.strip() or None
        changes["draft_edited"] = True
    if op.translation is not None:
        changes["translation"] = op.translation.strip() or None
        changes["translation_edited"] = True
        changes["sfx_guessed"] = False  # a person decided
    if op.typeset is not None or op.clear_typeset:
        empty = op.typeset is None or not op.typeset.model_dump(exclude_none=True)
        changes["typeset"] = None if op.clear_typeset or empty else op.typeset
    if op.style is not None or op.clear_style:
        changes["style"] = None if op.clear_style else op.style
    if op.sfx_reading is not None:
        changes["sfx_reading"] = op.sfx_reading.strip() or None
        changes["sfx_guessed"] = False  # a person confirmed what is drawn
    if op.glyphs is not None:
        changes["glyphs"] = op.glyphs
        changes["glyphs_edited"] = True
    if op.translate_from is not None:
        changes["translate_from"] = op.translate_from
    if op.sfx_confirmed:
        changes["sfx_guessed"] = False  # a person checked the guess and keeps it
    if changes.get("kind") is RegionKind.SFX:
        changes["sfx_hint"] = False  # the suggestion was accepted
        changes["sfx_hint_reason"] = None
    updated = region.model_copy(update=changes)
    key = outer_key(updated)
    if op.clear_quad:
        changes["quad"] = None
        geometry_changed = True
    elif op.quad is not None:
        changes["quad"] = op.quad
        changes[key] = quad_bounds(op.quad)
        geometry_changed = True
    elif region.quad is not None:
        if key != outer_key(region) or getattr(updated, key) is None:
            changes["quad"] = None  # the shape was the other box's
        elif getattr(updated, key) != getattr(region, key):
            changes["quad"] = map_quad(region.quad, getattr(region, key), getattr(updated, key))
    if geometry_changed and region.origin is RegionOrigin.AUTO:
        changes["edited"] = True
    return region.model_copy(update=changes)


def apply_ops(
    doc: ChapterRegions, ops: list[RegionOp], width: float, height: float, rtl: bool = False
) -> ChapterRegions:
    """Apply `ops` in order to a copy of `doc`; all-or-nothing (raises EditError)."""
    regions = {r.id: r for r in doc.regions}
    order = [r.id for r in doc.regions]
    suppressed = [list(b) for b in doc.suppressed]

    for op in ops:
        if isinstance(op, RegionCreate):
            region = op.region
            if region.id in regions:
                raise EditError(f"region id already exists: {region.id}")
            region = _normalized(region, width, height)
            _validate(region)
            regions[region.id] = region
            order.append(region.id)
            if region.origin is RegionOrigin.AUTO:  # undo of a delete: allow re-detection again
                box = outer_box(region)
                suppressed = [b for b in suppressed if not _same_box(b, box)]
        elif isinstance(op, RegionUpdate):
            if op.id not in regions:
                raise EditError(f"no such region: {op.id}")
            region = _normalized(_update(regions[op.id], op), width, height)
            _validate(region)
            regions[op.id] = region
        elif isinstance(op, RegionDelete):
            region = regions.pop(op.id, None)
            if region is None:
                raise EditError(f"no such region: {op.id}")
            order.remove(op.id)
            if region.origin is RegionOrigin.AUTO:
                suppressed.append(outer_box(region))

    ordered = reading_order([regions[i] for i in order], outer_box, rtl=rtl)
    return doc.model_copy(update={"regions": ordered, "suppressed": suppressed})
