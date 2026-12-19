"""Chinese text rules for lettering: punctuation, word segments, line wrapping, stub lines.

A port of EngineKit's Typesetter text logic (M5 P2). Word segmentation is jieba rather than Apple's
NaturalLanguage (user decision 2026-12-19): the same on every platform, and it keeps names and
words whole (美度, 没关系, 黏糊糊) where NaturalLanguage cut them.
"""

from __future__ import annotations

import functools
import logging
import re
from collections.abc import Callable

import jieba

jieba.setLogLevel(logging.WARNING)

#: Characters a line must not start with (kinsoku): they stick to the word before them.
NO_LINE_START = frozenset("，。、！？…」』）：；~～—!?♡♥")
#: Particles that close a sentence (还硬着呢！, 够了吧): never alone at the start of a line.
FINAL_PARTICLES = frozenset("呢吧啊嘛呀啦哦哟呐嘞")
#: Marks after which a line reads naturally.
PAUSE_MARKS = frozenset("，、。！？；： …!?～~")

_IDEOGRAPH = re.compile(r"[〆〇㐀-䶿一-鿿豈-﫿\U00020000-\U0003134f]")

Width = Callable[[str], float]  # width of a string at the current size and style
Limit = Callable[[int], float]  # width allowed to line i


def normalize(text: str) -> str:
    """Comic punctuation: runs of ！？ become compact half-width marks, three dots become ……"""
    out: list[str] = []
    run: list[str] = []

    def flush() -> None:
        if len(run) >= 2:
            out.extend("!" if c == "！" else "?" if c == "？" else c for c in run)
        else:
            out.extend(run)
        run.clear()

    for ch in text:
        if ch in "！？!?":
            run.append(ch)
        else:
            flush()
            out.append(ch)
    flush()
    return "".join(out).replace("...", "……").replace("…………", "……")


def is_ideograph(ch: str) -> bool:
    return bool(_IDEOGRAPH.fullmatch(ch))


def is_stub(line: str, leading: bool = False) -> bool:
    """A line holding a single Chinese character (with or without punctuation): 对, 我, 他……

    A first line that pauses (啊…/美度小姐…, 嗯，/当然啦。) is the scanlation's way of lettering a
    hesitation, not a stub.
    """
    han = [c for c in line if is_ideograph(c)]
    if len(han) != 1:
        return False
    if any(c.isnumeric() or (c.isalpha() and c not in han) for c in line):
        return False
    return not (leading and line and line[-1] in PAUSE_MARKS)


def split_paragraphs(text: str) -> list[str]:
    return [p for p in text.split("\n") if p]


def paragraphs(text: str, verbatim: bool) -> list[str]:
    """The text's line breaks to keep; a one-character line joins its neighbour (unless verbatim)."""
    parts = split_paragraphs(text)
    if verbatim or len(parts) <= 1:
        return parts
    i = 0
    while i < len(parts) and len(parts) > 1:
        if is_stub(parts[i], leading=i == 0):
            if i + 1 < len(parts):
                parts[i + 1] = parts[i] + parts[i + 1]
            else:
                parts[i - 1] += parts[i]
            del parts[i]
        else:
            i += 1
    return parts


@functools.lru_cache(maxsize=8192)
def segments(text: str) -> tuple[str, ...]:
    """Words with trailing punctuation glued on (a line never starts with ，。！？…)."""
    out: list[str] = []
    parts = list(jieba.cut(text, HMM=True))
    for k, part in enumerate(parts):
        rest = part
        while rest and rest[0] in NO_LINE_START and out:
            out[-1] += rest[0]
            rest = rest[1:]
        if not rest:
            continue
        # A sentence-final particle ends its phrase (着|呢…！ → 着呢…！): like punctuation, it never
        # starts a line. jieba cuts it off where NaturalLanguage kept 着呢, 了吧 whole.
        following = parts[k + 1] if k + 1 < len(parts) else ""
        if (
            rest in FINAL_PARTICLES
            and out
            and (not following or following[0] in NO_LINE_START or following[0] in PAUSE_MARKS)
        ):
            out[-1] += rest
            continue
        out.append(rest)
    return tuple(out)


def pause_cut(line: str) -> int | None:
    """Index just after the last pause mark in `line`, if it lies in the second half of the line."""
    if len(line) < 4:
        return None
    i = len(line) - 1
    while i > 0:
        if line[i - 1] in PAUSE_MARKS and line[i] not in PAUSE_MARKS:
            return i if i * 2 >= len(line) else None
        i -= 1
    return None


def wrap_characters(text: str, width: Width, limit: Limit) -> list[str]:
    """Character wrap with push-out kinsoku, for words longer than a line."""
    lines: list[str] = []
    current = ""
    for ch in text:
        candidate = current + ch
        if not current or width(candidate) <= limit(len(lines)):
            current = candidate
            continue
        cut = pause_cut(current)
        if ch in NO_LINE_START and cut is not None and cut < len(current):
            lines.append(current[:cut])
            current = current[cut:] + ch
        elif ch in NO_LINE_START:
            carry = ""
            while current and current[-1] in NO_LINE_START:
                carry = current[-1] + carry
                current = current[:-1]
            if current and len(current) > 1:
                last = current[-1]
                lines.append(current[:-1])
                current = last + carry + ch
            else:
                current = candidate  # a one-character line: nothing to push, let it overhang
        elif cut is not None:
            lines.append(current[:cut])
            current = current[cut:] + ch
        else:
            lines.append(current)
            current = ch
    if current:
        lines.append(current)
    return lines


def wrap(text: str, width: Width, limit: Limit) -> list[str]:
    """Greedy wrap breaking only between words; line i may be at most `limit(i)` wide."""
    lines: list[str] = []
    current = ""
    for unit in segments(text):
        candidate = current + unit
        if not current or width(candidate) <= limit(len(lines)):
            if not current and len(unit) > 1 and width(unit) > limit(len(lines)):
                return wrap_characters(text, width, limit)
            current = candidate
            continue
        cut = pause_cut(current)
        if cut is not None:
            lines.append(current[:cut])
            current = current[cut:] + unit
        else:
            lines.append(current)
            current = unit
    if current:
        lines.append(current)
    return lines


def destub(lines: list[str], width: Width, limit: Limit) -> list[str]:
    """Lines with a lone character mended: the word before it moves down, or a lone first line
    takes the next word, when the result still fits and leaves no new lone line."""
    out = list(lines)
    if len(out) <= 1:
        return out
    for i in range(len(out)):
        if not is_stub(out[i], leading=i == 0):
            continue
        if i > 0:
            units = segments(out[i - 1])
            if len(units) <= 1 or len(units[-1]) < 2:
                continue
            last = units[-1]
            prev, nxt = out[i - 1][: -len(last)], last + out[i]
            if width(nxt) <= limit(i) and not is_stub(prev, leading=i - 1 == 0):
                out[i - 1], out[i] = prev, nxt
        else:
            units = segments(out[1])
            if len(units) <= 1 or len(units[0]) < 2:
                continue
            first = units[0]
            head, rest = out[0] + first, out[1][len(first) :]
            if width(head) <= limit(0) and not is_stub(rest):
                out[0], out[1] = head, rest
    return out


def hard_wrap(paras: list[str], width: Width, line_width: float) -> list[str]:
    """Each paragraph on its own lines, wrapped only within itself when too wide."""
    out: list[str] = []
    for paragraph in paras:
        out += destub(wrap(paragraph, width, lambda _i: line_width), width, lambda _i: line_width)
    return out


def phrases(text: str) -> list[str]:
    """Text cut after every pause mark, each piece with the marks that follow it."""
    out: list[str] = []
    current = ""
    for i, ch in enumerate(text):
        current += ch
        nxt = text[i + 1] if i + 1 < len(text) else None
        if ch in PAUSE_MARKS and nxt is not None and nxt not in PAUSE_MARKS and nxt not in NO_LINE_START:
            out.append(current)
            current = ""
    if current:
        out.append(current)
    return out


def splits(n: int, parts: int) -> list[list[tuple[int, int]]]:
    """Every way to cut `n` items into `parts` consecutive non-empty groups (inclusive ranges)."""
    if parts < 1 or parts > n or n > 12:
        return []
    if parts == 1:
        return [[(0, n - 1)]]
    out: list[list[tuple[int, int]]] = []

    def go(start: int, left: int, acc: list[tuple[int, int]]) -> None:
        if left == 1:
            out.append([*acc, (start, n - 1)])
            return
        if start >= n - left + 1:
            return
        for end in range(start, n - left + 1):
            go(end + 1, left - 1, [*acc, (start, end)])

    go(0, parts, [])
    return out
