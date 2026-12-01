"""Fit a text to a token budget: ``llmslim.fit_text``, the MCP server's fit_context and the HTTP server's /fit."""

from __future__ import annotations

from typing import Optional, Union

from ._json_output import _shortener
from .core import compress
from .tokens import TokenCounter, _with_token_counter, count_tokens

_FIT_PASSES = 4
_FIT_SLACK = 1.02


@_with_token_counter
def fit_text(
    text: str,
    budget: int,
    query: Optional[str] = None,
    *,
    token_counter: Union[TokenCounter, str, None] = None,
) -> str:
    """Fit ``text`` to ``budget`` tokens, at most 2% over (``budget * 1.02``), focused on ``query`` when given.

    Text that already fits comes back unchanged. Longer text is shortened in one of two ways:

    - **JSON with a list** (an object or array, on one line or many) keeps every item of its longest list as one
      compact line, and the items related to ``query`` whole, as :func:`shorten_json` does. So a fact deep inside
      single-line JSON is kept, where compressing the JSON as text would keep only its start.
    - **Any other text** is compressed: the parts that answer ``query`` are kept first, in their original order,
      and logs and other line-structured text keep errors and mark what was left out. This includes text that
      only looks like JSON, JSON Lines, and JSON without a list of three or more items.

    The bound holds for any input. When shortening can't get within 2% of the budget (a text that is one long code
    block, say, which compression keeps whole), the result is cut to the longest head that fits ``budget``. The 2%
    keeps a text that compression brought close whole, instead of cutting off its end.

    The MCP tool ``fit_context`` and ``POST /v1/context/fit`` of ``llmslim serve`` return what this returns. It is
    deterministic and calls no model.

    Args:
        text: The text to fit: a document, a log, a tool output, JSON.
        budget: The token budget, in the tokens ``token_counter`` counts.
        query: Optional question or request. The parts (or the JSON items) related to it are kept first.
        token_counter: How to count tokens: a model name such as ``"claude-sonnet-4-5"`` (see
            :func:`llmslim.tokens.token_counter_for`) or a function from text to a number of tokens. Without it,
            the counter :func:`use_token_counter` made active, else the default count (tiktoken's
            ``cl100k_base``), which runs low for Claude models. Text and JSON are both counted with it.

    Returns:
        ``text`` itself when it fits, else a shorter text of at most ``budget * 1.02`` tokens.

    Raises:
        ValueError: If ``budget`` is not positive.

    Example:
        >>> from llmslim import fit_text
        >>> log = "\\n".join(f"12:00:{i % 60:02d} INFO request {i} ok" for i in range(5000))
        >>> short = fit_text(log + "\\nERROR: disk full on /var", 300, query="why did the job fail?")
        >>> "ERROR: disk full on /var" in short
        True
    """
    if budget <= 0:
        raise ValueError("budget must be a positive number of tokens")
    total = count_tokens(text)
    if total <= budget:
        return text
    as_json = _fit_json(text, budget, query)
    if as_json is not None:
        return as_json
    ratio = budget / total
    fitted = text
    tokens = total
    for _ in range(_FIT_PASSES):
        fitted = compress(text, target_ratio=min(ratio, 1.0), query=query or None).compressed_text
        tokens = count_tokens(fitted)
        if tokens <= budget * _FIT_SLACK:
            break
        ratio *= budget / tokens * 0.98
    if tokens > budget * _FIT_SLACK:
        fitted = _head_within(fitted, budget)
    return fitted


def _fit_json(text: str, budget: int, query: Optional[str]) -> Optional[str]:
    """``text`` as shortened JSON of at most ``budget * 1.02`` tokens, or ``None`` when it is not JSON with a list
    to shorten, which the text path then takes.

    The shortener aims for a budget without promising it, so a result that runs over is tried again with a smaller
    aim, and cut to ``budget`` when that doesn't bring it in (a document whose other fields alone are over the
    budget, or a budget smaller than the line that describes the list).
    """
    shorten = _shortener(text, query)
    if shorten is None:
        return None
    aim = budget
    shortened = ""
    for _ in range(_FIT_PASSES):
        attempt = shorten(aim)
        if attempt is None:
            return None
        shortened = attempt
        tokens = count_tokens(shortened)
        if tokens <= budget * _FIT_SLACK:
            return shortened
        aim = max(1, int(aim * budget / tokens * 0.98))
    return _head_within(shortened, budget)


def _head_within(text: str, budget: int) -> str:
    """The longest head of ``text`` within ``budget`` tokens, ending at whitespace when one is near the end."""
    # Bound the search first: grow a prefix until it is over the budget, so a huge text isn't counted whole each step.
    high = min(len(text), max(64, budget * 8))
    while high < len(text) and count_tokens(text[:high]) <= budget:
        high = min(len(text), high * 2)
    low = 0
    while low < high:
        middle = (low + high + 1) // 2
        if count_tokens(text[:middle]) <= budget:
            low = middle
        else:
            high = middle - 1
    head = text[:low]
    cut = max(head.rfind(" "), head.rfind("\n"))
    return head[:cut].rstrip() if cut > len(head) * 0.8 else head
