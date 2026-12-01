"""Shorten one long tool output, the way the proxy and the agent middleware do: once, deterministically, with a note.

Public as ``llmslim.shorten_tool_output`` and ``llmslim.TOOL_HINT``, and shared by :mod:`llmslim.proxy` (coding
agents) and :mod:`llmslim.integrations.langchain_agents` (LangChain agents).
JSON is left as it is unless asked for: in our Claude Code benchmark, agents given shortened JSON spent extra turns
fetching the fields that were cut, and the run cost more. When asked for, JSON with a list keeps every item, compactly
(see :mod:`llmslim._json_output`). Other text keeps errors, failures and
tracebacks first, then the lines most related to the call; runs of similar lines collapse into one line and a count,
and omitted spans are marked. Nothing here calls a model.
"""

from __future__ import annotations

from typing import Optional, Tuple, Union

from ._fit import fit_text
from ._json_output import is_json, shorten_json
from .tokens import TokenCounter, _with_token_counter, count_tokens

SHELL_HINT = "Run a narrower command to see more."
TOOL_HINT: str = "Call the tool again with a narrower request to see more."
"""The ``hint`` for :func:`shorten_tool_output` when the output came from a tool call, not from a shell command:
it ends the note with what the model can do to see the rest."""


@_with_token_counter
def shorten_tool_output(
    text: str,
    query: Optional[str] = None,
    *,
    min_tokens: int = 1500,
    keep_ratio: float = 0.35,
    min_keep: int = 1000,
    hint: str = SHELL_HINT,
    compress_json: bool = False,
    token_counter: Union[TokenCounter, str, None] = None,
) -> Optional[Tuple[str, int, int]]:
    """Shorten one long tool output before it enters an agent's context, with a note that says so.

    Short output is left alone. Longer output keeps about ``keep_ratio`` of its tokens, and never fewer than
    ``min_keep``:

    - **Logs and other text** keep errors, failures and tracebacks first, then the lines most related to ``query``.
      Runs of similar lines become one line and a count, and what was left out is marked.
    - **JSON** is left as it is unless ``compress_json`` is true. Then JSON with a list keeps every item as one
      compact line and the items related to ``query`` whole (see :func:`shorten_json`).

    The new text starts with one line in square brackets that tells the model the output was shortened, from how
    many tokens to about how many, what was kept, and ``hint``. Shorten each output once, when it arrives, and
    keep the result: the same input and options always give the same text, so a prompt cache keeps matching. It
    calls no model.

    Args:
        text: The tool output.
        query: The command or request that produced it (a shell command, the tool's arguments, the user's
            question). The lines or items related to it are kept first.
        min_tokens: Output of this many tokens or fewer is left alone.
        keep_ratio: The share of the output's tokens to aim for, between 0 and 1.
        min_keep: The fewest tokens to aim for, whatever ``keep_ratio`` gives. Output that is not longer than
            this is left alone.
        hint: The last sentence of the note: what the model can do to see more. The default suits shell
            commands ("Run a narrower command to see more."); :data:`TOOL_HINT` suits tool calls.
        compress_json: Also shorten JSON. Off by default: an agent that needs a field that was cut has to call
            the tool again.
        token_counter: How to count every token number here: a model name or a function from text to a number
            of tokens (see :func:`llmslim.tokens.token_counter_for`). Without it, the counter
            :func:`use_token_counter` made active, else the default count.

    Returns:
        ``(new_text, tokens_before, tokens_after)``, or ``None`` when ``text`` should be used as it is: it is
        short enough, it is JSON and ``compress_json`` is false, or shortening would not make it smaller.
        Tokens are counted with ``token_counter``, and ``tokens_after`` includes the note.

    Example:
        >>> from llmslim import TOOL_HINT, shorten_tool_output
        >>> output = "\\n".join(f"row {i}: synced ok" for i in range(4000)) + "\\nERROR: quota exceeded"
        >>> shortened = shorten_tool_output(output, "sync the rows", hint=TOOL_HINT)
        >>> if shortened is not None:
        ...     output, tokens_before, tokens_after = shortened
        >>> "ERROR: quota exceeded" in output
        True
    """
    before = count_tokens(text)
    if before <= min_tokens:
        return None
    budget = max(1, min_keep, int(before * keep_ratio))
    if budget >= before:
        return None
    json_text = is_json(text)
    if json_text and not compress_json:
        return None
    body = shorten_json(text, budget, query) if json_text else None
    if body is not None:
        kept = "every list item with its short fields, and the items related to the call whole"
    else:
        body = fit_text(text, budget, query)
        kept = "errors and the lines most related to the call"
    note = (
        f"[LLMSlim shortened this tool output from {before:,} to about {count_tokens(body):,} tokens, keeping {kept}. "
        f"{hint}]\n"
    )
    new_text = note + body
    after = count_tokens(new_text)
    if after >= before:
        return None
    return new_text, before, after
