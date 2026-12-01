"""What :class:`~llmslim.memory.Memory` does to text before storing it: :class:`Screen` and what it reports.

The patterns live in ``_redact``; ``llmslim import`` (:func:`~llmslim.memory.import_history`) and every writer of
:class:`~llmslim.memory.Memory` (``add``, ``update``, ``llmslim serve``, ``llmslim mcp``) screen through here.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import (
    AbstractSet,
    Any,
    Callable,
    ClassVar,
    Dict,
    FrozenSet,
    Iterable,
    List,
    Optional,
    Tuple,
    Union,
)

from ._redact import DEFAULT_KINDS, KINDS, PERSONAL_KINDS, Finding, scan
from ._types import MemoryItem


def _counts(findings: Iterable[Finding]) -> Dict[str, int]:
    return dict(Counter(finding.kind for finding in findings))


@dataclass(frozen=True)
class ScreenResult:
    """What a screen did to one text.

    ``text`` is what is stored: the text with each value found replaced by ``[REDACTED:<kind>]``, or ``None`` when the
    screen refused the text, which is then not stored at all. ``findings`` says what was found: one
    :class:`~llmslim.memory.Finding` per value, with its kind and its position in the text as given, never the
    value.

    A screen of your own may return a ``ScreenResult``, plain text (what to store) or ``None`` (refuse it).
    """

    text: Optional[str]
    findings: Tuple[Finding, ...] = ()

    def __post_init__(self) -> None:
        if self.text is not None and not isinstance(self.text, str):
            raise TypeError(f"text must be a string or None, not {type(self.text).__name__}")
        findings = tuple(self.findings)
        for finding in findings:
            if not isinstance(finding, Finding):
                raise TypeError(f"findings must be Finding objects, not {type(finding).__name__}")
        object.__setattr__(self, "findings", findings)

    @property
    def refused(self) -> bool:
        """True when the text is not to be stored."""
        return self.text is None

    @property
    def found(self) -> Dict[str, int]:
        """How many values of each kind were found: ``{"password": 1}``."""
        return _counts(self.findings)

    def to_dict(self) -> Dict[str, Any]:
        """``refused``, ``found`` and ``findings`` as JSON-ready data. The text is left out, so this can be logged."""
        return {
            "refused": self.refused,
            "found": self.found,
            "findings": [finding.to_dict() for finding in self.findings],
        }


@dataclass(frozen=True)
class Screen:
    """Which sensitive values :class:`~llmslim.memory.Memory` masks, or refuses to store, before it writes a turn.

    ``Memory(screen=True)``, the default, is ``Screen()``: every value of the kinds in ``Screen.DEFAULT`` (keys,
    tokens, private keys, passwords and PINs after their label, one-time codes, card numbers that pass the Luhn
    check) is replaced with ``[REDACTED:<kind>]``, the label and the rest of the turn kept. Personal identifiers
    (``Screen.PERSONAL``: ``us-ssn``, ``in-aadhaar``, ``in-pan``, ``in-gstin``, ``iban``, ``in-ifsc``, ``swift-bic``,
    ``upi-id``, ``bank-account``) and ``long-number`` (nine or more digits) are opt-in: an assistant may be asked to
    remember them, and their shapes are shared with phone numbers, order numbers and product codes. ``Screen.ALL`` is
    every kind. Detection is a fixed set of patterns, with no model call. It is a safety net, not a guarantee: a
    secret in a shape it does not know, or one that reads like ordinary words, is stored as given. See
    ``docs/MEMORY.md``, Screening what is stored.

    Calling a screen on a text returns a :class:`ScreenResult`.

    Args:
        mask: The kinds whose values are replaced with ``[REDACTED:<kind>]``.
        refuse: The kinds that keep a whole text out of memory: a turn holding one is not stored. They are looked
            for whether or not they are in ``mask``.

    Raises:
        ValueError: A kind that is not in ``Screen.ALL``.

    Example:
        >>> from llmslim.memory import Memory, Screen
        >>> memory = Memory("memory.db", screen=Screen(mask=Screen.DEFAULT | Screen.PERSONAL))
        >>> strict = Memory("memory.db", screen=Screen(refuse=Screen.PERSONAL))
        >>> Screen()("The wifi password is BlueFern42").text
        'The wifi password is [REDACTED:password]'
    """

    #: Credentials and card numbers: masked by ``Screen()``.
    DEFAULT: ClassVar[FrozenSet[str]] = DEFAULT_KINDS
    #: Personal identifiers: national and tax ids, bank codes and account numbers, payment handles.
    PERSONAL: ClassVar[FrozenSet[str]] = PERSONAL_KINDS
    #: Every kind, ``long-number`` included.
    ALL: ClassVar[FrozenSet[str]] = frozenset(KINDS)

    mask: AbstractSet[str] = DEFAULT_KINDS
    refuse: AbstractSet[str] = frozenset()

    def __post_init__(self) -> None:
        for name in ("mask", "refuse"):
            value = getattr(self, name)
            if isinstance(value, str):
                raise TypeError(f"{name} must be a set of kind names, not one string")
            kinds = frozenset(value)
            unknown = sorted(str(kind) for kind in kinds - self.ALL)
            if unknown:
                raise ValueError(
                    f"unknown kind in {name}: {', '.join(unknown)}; the kinds are {', '.join(KINDS)}"
                )
            object.__setattr__(self, name, kinds)

    def __call__(self, text: str) -> ScreenResult:
        """``text`` screened: masked, or refused when it holds a kind in ``refuse``."""
        masked, findings = scan(text, self.mask | self.refuse)
        if any(finding.kind in self.refuse for finding in findings):
            return ScreenResult(None, findings)
        return ScreenResult(masked, findings)


@dataclass(frozen=True)
class Screened:
    """What the screen did to one message of a :meth:`Memory.add <llmslim.memory.Memory.add>` call.

    There is one for each message the screen changed or refused, in :attr:`AddedTurns.screened`. It holds kinds and
    positions, never a value or the text, so it can be logged as it is.

    Attributes:
        index: Which message of the call, counted from 0 (a single message is 0).
        id: The id of the stored turn, or ``None`` when the message was refused and not stored.
        refused: True when the message was not stored.
        findings: What was found: the kind of each value and its position in the message's text as given.
    """

    index: int
    id: Optional[str]
    refused: bool
    findings: Tuple[Finding, ...] = ()

    @property
    def found(self) -> Dict[str, int]:
        """How many values of each kind were found: ``{"card": 1}``."""
        return _counts(self.findings)

    def to_dict(self) -> Dict[str, Any]:
        """The record as JSON-ready data."""
        return {
            "index": self.index,
            "id": self.id,
            "refused": self.refused,
            "found": self.found,
            "findings": [finding.to_dict() for finding in self.findings],
        }


class AddedTurns(List[MemoryItem]):
    """The turns :meth:`Memory.add <llmslim.memory.Memory.add>` stored: a list of them, which also says what the
    screen did.

    ``screened`` has a :class:`Screened` for each message the screen changed or refused, in message order. It is
    empty when the screen found nothing or is off. A refused message is in ``screened`` only: it was not stored, so
    it is not in the list.
    """

    screened: Tuple[Screened, ...]

    def __init__(self, items: Iterable[MemoryItem] = (), screened: Iterable[Screened] = ()) -> None:
        super().__init__(items)
        self.screened = tuple(screened)

    @property
    def refused(self) -> int:
        """How many messages the screen kept out of memory."""
        return sum(1 for entry in self.screened if entry.refused)


#: What ``screen`` takes: ``True`` (``Screen()``), ``False`` (store text as given), a :class:`Screen`, or a function of
#: the text that returns a :class:`ScreenResult`, the text to store, or ``None`` to refuse it.
ScreenOption = Union[bool, Screen, Callable[[str], Any]]

_DEFAULT = Screen()

#: The screens the command line names (``--screen``).
PRESETS: Dict[str, ScreenOption] = {
    "default": True,
    "personal": Screen(mask=DEFAULT_KINDS | PERSONAL_KINDS),
    "all": Screen(mask=frozenset(KINDS)),
    "off": False,
}


def check(value: Any, name: str = "screen") -> None:
    """Raise ``TypeError`` unless ``value`` is something ``screen`` takes."""
    if not (isinstance(value, bool) or callable(value)):
        raise TypeError(
            f"{name} must be True, False, a Screen or a function of the text, not {type(value).__name__}"
        )


def resolve(value: ScreenOption) -> Optional[Callable[[str], ScreenResult]]:
    """``value`` as a function from text to :class:`ScreenResult`, or ``None`` for no screen."""
    check(value)
    if value is False:
        return None
    if value is True:
        return _DEFAULT
    if isinstance(value, Screen):
        return value
    own: Callable[[str], Any] = value

    def run(text: str) -> ScreenResult:
        out = own(text)
        if isinstance(out, ScreenResult):
            result = out
        elif out is None or isinstance(out, str):
            result = ScreenResult(out)
        else:
            raise TypeError(
                f"a screen must return text, None or a ScreenResult, not {type(out).__name__}"
            )
        if result.text is not None and not result.text.strip():
            return ScreenResult(None, result.findings)  # nothing left to store
        return result

    return run
