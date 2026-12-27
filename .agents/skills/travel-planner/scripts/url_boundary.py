"""URL token boundary detection in plain text (candidate regex + focused delimiter/trim rules).

Actual URL parsing and component splitting stays in ``urllib.parse.urlsplit`` / ``urlunsplit``
inside ``boundary.sanitize_public_url``. This module only determines where an embedded URL token
ends inside surrounding prose (Markdown links, CJK directions, quoted labels, balanced brackets).
"""
from __future__ import annotations

import re

_TRAILING_URL_PUNCT = ".,;:!?"
# Exact stop set: ASCII angle/double-quote/backtick and CJK closing/sentence punctuation.
# Never unconditionally stop on U+2019 `’` (King’s_Cross), fullwidth colon `：` (１２：３０),
# ideographic comma `、` (东京、横浜), fullwidth digits `２`, or halfwidth katakana `ﾄｳｷｮｳ`.
_URL_STOP_CHARS = frozenset('<>"`）】，；。！？')
_URL_CANDIDATE_SPAN_RE = re.compile(r'[^\s<>"`）】，；。！？]*')
_SPECIAL_DELIM_RE = re.compile(r"[()\[\]'’]")

_WRAPPED_APOS_NEXT_CHARS = frozenset("_-~%")
_UNWRAPPED_APOS_NEXT_CHARS = frozenset("_-~/%&?=#+.")
_ITEM_SEP_BEFORE_QUOTE = frozenset(",;/+&|-")
_QUERY_CONT_CHARS = frozenset("-._~%!$&*+,;=:@/?#")
_QUOTED_VALUE_PREV_CHARS = frozenset("=?&,:/#(")


def _is_cjk_prose_char(ch: str) -> bool:
    cp = ord(ch)
    return (
        0x3040 <= cp <= 0x30FF
        or 0x3400 <= cp <= 0x4DBF
        or 0x4E00 <= cp <= 0x9FFF
        or 0xAC00 <= cp <= 0xD7AF
        or 0xF900 <= cp <= 0xFAFF
    )


def _is_internal_apos_next(ch: str, *, wrapped: bool) -> bool:
    if ch.isalnum() and not _is_cjk_prose_char(ch):
        return True
    allowed = _WRAPPED_APOS_NEXT_CHARS if wrapped else _UNWRAPPED_APOS_NEXT_CHARS
    return ch in allowed


def _has_query_continuation(cand: str, pos: int) -> bool:
    """Return True if ``cand[pos:]`` has top-level query syntax (``&`` or ``=``) before any stop/link."""
    n = len(cand)
    pa = 0
    sq = 0
    j = pos
    while j < n:
        cj = cand[j]
        if cj in "{}" or cand.startswith("://", j):
            return False
        if cj == "(":
            pa += 1
        elif cj == ")":
            if pa == 0:
                return False
            pa -= 1
        elif cj == "[":
            sq += 1
        elif cj == "]":
            if sq == 0:
                return False
            sq -= 1
        elif cj in "&=" and pa == 0 and sq == 0:
            return True
        j += 1
    return False


def _paren_continues_query(cand: str, pos: int, *, wrapped_paren: bool) -> bool:
    """Decide whether an unmatched ``)`` at ``pos`` is inside a continuing query rather than closing prose."""
    in_query = "?" in cand[:pos] or "#" in cand[:pos]
    nxt = cand[pos + 1] if pos + 1 < len(cand) else ""
    if not in_query or not nxt:
        return False
    if not wrapped_paren:
        is_ascii_cont = nxt.isascii() and (nxt.isalnum() or nxt in _QUERY_CONT_CHARS)
        return is_ascii_cont or _has_query_continuation(cand, pos + 1)
    is_q_nxt = (nxt.isascii() and (nxt.isalnum() or nxt in "&=%_-~")) or _has_query_continuation(cand, pos + 1)
    if not is_q_nxt:
        return False
    for j in range(pos + 1, len(cand)):
        cj = cand[j]
        if cj in "([{}":
            return False
        if cand.startswith("://", j):
            return False
        if cj == ")":
            return True
    return False


def _wrapped_quote_continues(
    cand: str,
    pos: int,
    *,
    close_q: str,
    open_q: str,
    sq_br: int,
    paren: int,
) -> bool:
    """For a quote-wrapped URL (``'url'`` / ``‘url’``), check whether ``cand[pos]`` is an internal apostrophe."""
    n = len(cand)
    if pos + 1 >= n or not _is_internal_apos_next(cand[pos + 1], wrapped=True):
        return False
    j_sq, j_pa = sq_br, paren
    for j in range(pos + 1, n):
        cj = cand[j]
        if cj in "{}":
            return False
        if cj == close_q:
            return True
        if (
            cj in _ITEM_SEP_BEFORE_QUOTE
            and j + 1 < n
            and cand[j + 1] == open_q
            and (open_q != close_q or j == pos + 1)
        ):
            return False
        if cj == "[":
            j_sq += 1
        elif cj == "]":
            if j_sq == 0:
                return False
            j_sq -= 1
        elif cj == "(":
            j_pa += 1
        elif cj == ")":
            if j_pa == 0:
                return False
            j_pa -= 1
    return False


def _is_unwrapped_prose_label(cand: str, pos: int) -> bool:
    """Detect a trailing short quoted label like ``?b=x'Gate-B'`` attached to an unwrapped URL."""
    close_idx = cand.find("'", pos + 1)
    if close_idx <= pos + 1:
        return False
    label = cand[pos + 1:close_idx]
    if any(c in label for c in "?&=/#"):
        return False
    after = cand[close_idx + 1] if close_idx + 1 < len(cand) else ""
    return not after or after in _TRAILING_URL_PUNCT or _is_cjk_prose_char(after)


def _trim_trailing_url_punct(cand: str, end: int) -> int:
    """Trim sentence-ending punctuation and excess unmatched trailing ``)``."""
    while end > 0:
        last = cand[end - 1]
        if last in _TRAILING_URL_PUNCT:
            end -= 1
        elif last == ")" and cand[:end].count(")") > cand[:end].count("("):
            end -= 1
        else:
            break
    return end


def scan_url_end(text: str, start: int, *, scan_from: int | None = None) -> int:
    """Return the exact end index in ``text`` for a URL token starting at ``start``.

    Step 1 grabs the maximal contiguous non-stop candidate span with a single regex match.
    Step 2 fast-paths candidates without ``()[]'’`` directly to trailing punctuation trim.
    Step 3 resolves balanced brackets/parens, wrapping quotes, and adjacent CJK/quoted prose.
    """
    prefix_end = 0 if scan_from is None else max(0, scan_from - start)
    span_match = _URL_CANDIDATE_SPAN_RE.match(text, start + prefix_end)
    cand_end = span_match.end() if span_match else (start + prefix_end)
    cand = text[start:cand_end]
    cand_len = len(cand)

    # Fast path: 95%+ of URLs contain no brackets, parens, or apostrophes/quotes after prefix_end.
    if not _SPECIAL_DELIM_RE.search(cand, prefix_end):
        return start + _trim_trailing_url_punct(cand, cand_len)

    wrapped_sq = start > 0 and text[start - 1] == "'"
    wrapped_curly_sq = start > 0 and text[start - 1] == "‘"
    wrapped_paren = start > 0 and text[start - 1] == "("

    sq_br = 0
    paren = 0
    for ck in cand[:prefix_end]:
        if ck == "[":
            sq_br += 1
        elif ck == "]" and sq_br > 0:
            sq_br -= 1
        elif ck == "(":
            paren += 1
        elif ck == ")" and paren > 0:
            paren -= 1

    in_unwrapped_sq = False
    end = cand_len
    for m in _SPECIAL_DELIM_RE.finditer(cand, prefix_end):
        i = m.start()
        ch = m.group(0)
        if ch == "[":
            sq_br += 1
        elif ch == "]":
            if sq_br == 0:
                end = i
                break
            sq_br -= 1
            if (
                sq_br == 0
                and paren == 0
                and i + 1 < cand_len
                and _is_cjk_prose_char(cand[i + 1])
                and not _has_query_continuation(cand, i + 1)
            ):
                end = i + 1
                break
        elif ch == "(":
            paren += 1
        elif ch == ")":
            if paren == 0:
                if not _paren_continues_query(cand, i, wrapped_paren=wrapped_paren):
                    end = i
                    break
            else:
                paren -= 1
        elif (ch == "'" and wrapped_sq) or (ch == "’" and wrapped_curly_sq):
            open_q = "'" if ch == "'" else "‘"
            if not _wrapped_quote_continues(cand, i, close_q=ch, open_q=open_q, sq_br=sq_br, paren=paren):
                end = i
                break
        elif ch == "'":
            if in_unwrapped_sq:
                in_unwrapped_sq = False
                continue
            if i + 1 >= cand_len:
                end = i
                break
            nx = cand[i + 1]
            if not _is_internal_apos_next(nx, wrapped=False):
                end = i
                break
            if nx in _ITEM_SEP_BEFORE_QUOTE and i + 2 < cand_len and cand[i + 2] == "'":
                end = i
                break
            if i > 0 and cand[i - 1] in _QUOTED_VALUE_PREV_CHARS:
                in_unwrapped_sq = True
            elif _is_unwrapped_prose_label(cand, i):
                end = i
                break

    return start + _trim_trailing_url_punct(cand, end)


# Backwards-compatible alias used by boundary.py and handbook.py
_scan_url_end = scan_url_end
