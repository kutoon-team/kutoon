"""Human edits to a glossary: upsert (whole entry, becomes locked) or delete."""

from __future__ import annotations

from kutoon_engine.schemas import Glossary, GlossaryDelete, GlossaryEntryKind, GlossaryOp, GlossaryUpsert


class GlossaryEditError(ValueError):
    pass


def apply_glossary_ops(glossary: Glossary, ops: list[GlossaryOp]) -> Glossary:
    g = glossary.model_copy(deep=True)
    for op in ops:
        if isinstance(op, GlossaryUpsert):
            entry = {
                GlossaryEntryKind.CHARACTER: op.character,
                GlossaryEntryKind.TERM: op.term,
                GlossaryEntryKind.ADDRESS: op.address,
            }[op.kind]
            if entry is None:
                raise GlossaryEditError(f"upsert {op.kind.value} needs the {op.kind.value} entry")
            if not entry.ko.strip() or not entry.zh.strip():
                raise GlossaryEditError("韩文和中文都不能为空")
            entry = entry.model_copy(update={"locked": True, "ko": entry.ko.strip(), "zh": entry.zh.strip()})
            items = _items(g, op.kind)
            if op.kind is GlossaryEntryKind.ADDRESS:
                ids = {c.id for c in g.characters}
                if entry.from_id not in ids or entry.to_id not in ids:
                    raise GlossaryEditError("称呼的说话人和对象必须是人物表里的人")
            index = next((i for i, e in enumerate(items) if e.id == entry.id), None)
            if index is None:
                items.append(entry)
            else:
                items[index] = entry
        elif isinstance(op, GlossaryDelete):
            items = _items(g, op.kind)
            before = len(items)
            items[:] = [e for e in items if e.id != op.id]
            if len(items) == before:
                raise GlossaryEditError(f"no such {op.kind.value}: {op.id}")
            if op.kind is GlossaryEntryKind.CHARACTER:  # addresses of a deleted person go with them
                g.addresses = [a for a in g.addresses if op.id not in (a.from_id, a.to_id)]
    return g


def _items(g: Glossary, kind: GlossaryEntryKind) -> list:
    return {
        GlossaryEntryKind.CHARACTER: g.characters,
        GlossaryEntryKind.TERM: g.terms,
        GlossaryEntryKind.ADDRESS: g.addresses,
    }[kind]
