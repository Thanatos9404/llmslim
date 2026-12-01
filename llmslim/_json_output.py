"""Shorten a JSON tool result without silently dropping items.

Line-based selection treats JSON as lines, so a list of 80 issues keeps a window of a few and drops the rest without a
trace. Agents use list results to choose what to do next, so here:

- **Every item of a list stays**, as one compact line with its short identifying fields: ids, names, titles, states,
  dates, numbers and flags. Long text is cut to its first words; nested lists and objects become ``[12 items]`` or a
  few short fields.
- **Items related to the call stay whole**, ranked by the words they share with it.
- Only if even the compact lines don't fit are items dropped, from the middle, with a line saying how many and which
  numbers they had.

The output is deterministic. Nothing here calls a model.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from .tokens import TokenCounter, _with_token_counter, count_tokens

_SHORT = 80  # characters a string keeps in a compact item
_MIN_ITEMS = 3  # smaller lists aren't worth restructuring
_WHOLE_SHARE = 0.5  # share of the budget that related items may use whole

# JSON allows half of a surrogate pair on its own ("\ud83d"). Python reads it, but it can't be encoded as UTF-8, so
# it is written back the way JSON writes it.
_SURROGATE = re.compile("[\ud800-\udfff]")


def _escaped(text: str) -> str:
    if _SURROGATE.search(text) is None:
        return text
    return _SURROGATE.sub(lambda match: f"\\u{ord(match.group()):04x}", text)


def _dumps(value: Any) -> str:
    return _escaped(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


# Fields that identify an item, kept at the tightest level.
_IDENTITY = (
    "id",
    "number",
    "key",
    "name",
    "title",
    "slug",
    "state",
    "status",
    "type",
    "kind",
    "created_at",
    "updated_at",
    "createdAt",
    "updatedAt",
    "date",
    "url",
    "path",
)
# (characters a string keeps, whether only identity fields stay); tried in order until every item fits.
_LEVELS = ((_SHORT, False), (40, False), (40, True))


def _short(value: Any, limit: int = _SHORT, depth: int = 0) -> Any:
    """A compact view of one value: short scalars as they are, long text cut, nesting summarized."""
    if isinstance(value, str):
        return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, list):
        if not value:
            return []
        if (
            depth == 0
            and all(isinstance(v, (str, int, float, bool)) for v in value)
            and len(_dumps(value)) <= limit
        ):
            return value
        return f"[{len(value)} items]"
    if isinstance(value, dict):
        if depth >= 1:
            return "{…}"
        inner = {
            k: _short(v, limit, depth + 1)
            for k, v in value.items()
            if isinstance(v, (str, int, float, bool))
        }
        kept = dict(list(inner.items())[:3])
        return kept or "{…}"
    return str(value)[:limit]


def _compact(item: Any, limit: int = _SHORT, identity_only: bool = False) -> Any:
    if isinstance(item, dict):
        fields = item
        if identity_only:
            picked = {key: value for key, value in item.items() if key in _IDENTITY}
            fields = picked or dict(list(item.items())[:2])
        return {key: _short(value, limit) for key, value in fields.items()}
    return _short(item, limit)


def _label(item: Any, index: int) -> str:
    """How a dropped item is named in the marker line: its id, number or name, else its position."""
    if isinstance(item, dict):
        for key in ("number", "id", "key", "name", "title", "slug", "uuid"):
            value = item.get(key)
            if isinstance(value, (str, int)) and len(str(value)) <= 40:
                return str(value)
    return f"#{index}"


def _largest_list(
    data: Any, path: Tuple[Any, ...] = ()
) -> Optional[Tuple[Tuple[Any, ...], List[Any]]]:
    """The longest list of items in ``data`` (the list itself, or one inside an envelope like ``{"items": [...]}``)."""
    best: Optional[Tuple[Tuple[Any, ...], List[Any]]] = None
    if isinstance(data, list) and len(data) >= _MIN_ITEMS:
        best = (path, data)
    if isinstance(data, dict):
        for key, value in data.items():
            found = _largest_list(value, path + (key,)) if len(path) < 2 else None
            if found and (best is None or len(found[1]) > len(best[1])):
                best = found
    return best


_NOT_JSON = object()


def _parse(text: str) -> Any:
    """``text`` parsed, when it is a JSON object or array (surrounding whitespace allowed), else ``_NOT_JSON``."""
    stripped = text.strip()
    if not stripped or stripped[0] not in "[{":
        return _NOT_JSON
    try:
        return json.loads(stripped)
    except (ValueError, RecursionError):  # RecursionError: nested deeper than Python can parse
        return _NOT_JSON


def is_json(text: str) -> bool:
    """Whether ``text`` is a JSON object or array.

    Surrounding whitespace is allowed. A JSON scalar (``"text"``, ``42``, ``true``, ``null``), text that only
    starts like JSON, several JSON documents one after another (JSON Lines) and JSON nested too deeply for Python
    to parse all give ``False``. The text is parsed to find out, so the time grows with its length.

    Args:
        text: The text to check.

    Returns:
        ``True`` when the whole of ``text`` is one JSON object or array. It never raises.

    Example:
        >>> from llmslim import is_json
        >>> is_json('{"events": []}'), is_json("[1, 2"), is_json("42")
        (True, False, False)
    """
    return _parse(text) is not _NOT_JSON


@_with_token_counter
def shorten_json(
    text: str,
    budget: int,
    query: Optional[str] = None,
    *,
    token_counter: Union[TokenCounter, str, None] = None,
) -> Optional[str]:
    """Shorten a JSON document to about ``budget`` tokens without silently dropping list items.

    The longest list in the document (the document itself, or a list one or two keys inside it, as in
    ``{"items": [...]}`` or ``{"data": {"items": [...]}}``) is written one item per line:

    - every item stays, in a compact form with its short fields (ids, names, titles, states, dates, numbers and
      flags; long text is cut to its first words, and nested lists and objects are summarized);
    - the items that share the most words with ``query`` stay whole, in up to half of the budget;
    - only when even the compact lines don't fit are items dropped, from the middle, with a line that says how
      many and names them.

    The result starts with a line that describes the list, then the document's other top-level fields, compacted.
    It is text for a model to read, not JSON. It is deterministic and calls no model.

    Args:
        text: A JSON object or array (surrounding whitespace allowed).
        budget: Tokens to aim for, in the tokens ``token_counter`` counts. The result is about this size, not a hard
            bound: the first lines and the dropped-items line can take it over. :func:`fit_text` holds JSON to
            its budget.
        query: Optional words (a question, or the call that produced the JSON) that pick the items kept whole.
        token_counter: How to count tokens: a model name or a function from text to a number of tokens (see
            :func:`llmslim.tokens.token_counter_for`). Without it, the counter :func:`use_token_counter` made
            active, else the default count.

    Returns:
        The shortened text, or ``None`` when there is nothing to shorten this way: ``text`` is not a JSON object
        or array (see :func:`is_json`), it has no list of three or more items at those levels, or it is nested
        too deeply to write out. A caller then shortens it as text, as :func:`fit_text` does.

    Raises:
        ValueError: If ``budget`` is not positive.

    Example:
        >>> import json
        >>> from llmslim import shorten_json
        >>> events = [{"id": i, "title": f"Review {i}", "notes": "Bring the slides. " * 40} for i in range(200)]
        >>> events[150]["title"] = "Dentist, 4 pm"
        >>> short = shorten_json(json.dumps({"events": events, "next": None}), 3000, query="dentist")
        >>> print("\\n".join(short.splitlines()[:3]))
        JSON list at .events: 200 items, one per line; the 1 related to the call are whole, the others show their short fields.
        Around the list: {"next":null}
        {"id":0,"title":"Review 0"}
    """
    if budget <= 0:
        raise ValueError("budget must be a positive number of tokens")
    shorten = _shortener(text, query)
    return None if shorten is None else shorten(budget)


def _shortener(text: str, query: Optional[str] = None) -> Optional[Callable[[int], Optional[str]]]:
    """A function of the budget that shortens ``text`` as :func:`shorten_json` does, or ``None`` when ``text`` is
    not JSON with a list to shorten.

    What doesn't depend on the budget (parsing, finding the list, scoring every item against the query) is done
    once, here, so a caller that tries several budgets, as :func:`fit_text` does, pays for it once. The function
    gives ``None`` for a document nested too deeply to write back out.
    """
    data = _parse(text)
    if data is _NOT_JSON:
        return None
    found = _largest_list(data)
    if found is None:
        return None
    path, items = found
    try:
        ranked = _related(items, query)
        envelope = _envelope(data, path)
    except RecursionError:
        return None

    def shorten(budget: int) -> Optional[str]:
        try:
            return _escaped(_render(path, items, ranked, envelope, budget))
        except RecursionError:
            return None

    return shorten


def _related(items: List[Any], query: Optional[str]) -> List[int]:
    """The positions of the items that share a word with ``query``, the ones that share the most first."""
    from .focus import (
        terms,  # here, so that importing llmslim does not load query-focused selection
    )

    wanted = set(terms(query)) if query else set()
    if not wanted:
        return []
    scores = [len(wanted & set(terms(_dumps(item)))) for item in items]
    return sorted((i for i in range(len(items)) if scores[i] > 0), key=lambda i: (-scores[i], i))


def _render(
    path: Tuple[Any, ...], items: List[Any], ranked: List[int], envelope: str, budget: int
) -> str:
    """The list as lines within ``budget`` tokens. Tokens are counted only for lines that can still be kept, so
    the work is bounded by the budget, not by the number of items (60,000 short items cost 60,000 dictionary
    lookups, not 60,000 calls of the tokenizer for each level)."""
    whole: Dict[int, str] = {}
    used = 0
    for index in ranked:
        if used + 1 > budget * _WHOLE_SHARE:  # full: no line is shorter than one token
            break
        line = _dumps(items[index])
        cost = count_tokens(line)
        if used + cost > budget * _WHOLE_SHARE:
            continue
        whole[index] = line
        used += cost
    room = budget - count_tokens(envelope) - 30  # 30: the header line

    def compact(index: int, limit: int, identity_only: bool) -> str:
        return whole.get(index) or _dumps(_compact(items[index], limit, identity_only))

    # The roomiest level at which every item fits.
    lines: Dict[int, str] = {}
    dropped: List[int] = []
    for limit, identity_only in _LEVELS:
        lines, total = {}, 0
        for index in range(len(items)):
            line = compact(index, limit, identity_only)
            total += count_tokens(line)
            if total > room:
                break
            lines[index] = line
        else:
            break
    else:
        # None: at the tightest level, drop from the middle, never related items, until the list fits. What stays
        # is the items farthest from the middle, so they are taken from the far end until the room runs out.
        middle = len(items) // 2
        order = sorted(
            (i for i in range(len(items)) if i not in whole), key=lambda i: (abs(i - middle), i)
        )
        lines = dict(whole)
        left = room - used
        kept_from = len(order)
        for position in range(len(order) - 1, -1, -1):
            line = compact(order[position], limit, identity_only)
            left -= count_tokens(line)
            if left < 0:
                break
            lines[order[position]] = line
            kept_from = position
        dropped = sorted(order[:kept_from])

    body: List[str] = []
    marker_done = False
    for index in range(len(items)):
        if index in lines:
            body.append(lines[index])
        elif not marker_done:
            labels = [_label(items[i], i) for i in dropped[:12]]
            shown = ", ".join(labels) + (", …" if len(dropped) > 12 else "")
            body.append(f"… [{len(dropped)} more items not shown: {shown}]")
            marker_done = True
    where = (
        "".join(f"[{key!r}]" if isinstance(key, int) else f".{key}" for key in path)
        or "(top level)"
    )
    header = f"JSON list at {where}: {len(items)} items, one per line"
    if whole:
        header += (
            f"; the {len(whole)} related to the call are whole, the others show their short fields"
        )
    else:
        header += ", with their short fields"
    parts = [header + "."]
    if envelope:
        parts.append(f"Around the list: {envelope}")
    parts.extend(body)
    return "\n".join(parts)


def _envelope(data: Any, path: Tuple[Any, ...]) -> str:
    """The rest of the document around the list (counts, cursors, totals), compacted, or ''."""
    if not path or not isinstance(data, dict):
        return ""
    view = {key: _short(value) for key, value in data.items() if key != path[0]}
    return _dumps(view) if view else ""
