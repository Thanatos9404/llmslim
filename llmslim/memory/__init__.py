"""Agent memory with no LLM in the loop.

:class:`Memory` keeps every turn verbatim (no extraction model on the way in) and, at read time, selects the part of
the history that answers a question within a token budget, with the query-focused selection LLMSlim benchmarks
against Mem0 and Zep. Turns live in a :class:`MemoryStore`: in this process (:class:`InMemoryStore`), in a SQLite
file (:class:`SQLiteStore`), in Postgres (:class:`PostgresStore`, ``pip install "llmslim[postgres]"``) or in MongoDB
(:class:`MongoStore`, ``pip install "llmslim[mongodb]"``).

``Memory.search(..., explain=True)`` also says why each turn was kept, cut or left out (:class:`SearchExplanation`).

Before a turn is stored it goes through a screen (:class:`Screen`): by default credentials and card numbers are
stored as ``[REDACTED:<kind>]``, and ``Memory.add`` reports what was masked or refused (:class:`AddedTurns`,
:class:`Screened`, :class:`Finding`). It is pattern matching: a safety net, not a guarantee.

Coming from Mem0? :class:`llmslim.memory.compat.Mem0Memory` has Mem0's method names and return shapes, and
:func:`import_history` (``llmslim import``) brings in a Mem0 export, Claude Code transcripts, ChatGPT and Claude.ai
data exports, or generic JSONL.
"""

from ._core import Memory
from ._import import import_history
from ._import_types import HistoryImportError, ImportedSession, ImportLimits, ImportReport
from ._redact import Finding
from ._screen import AddedTurns, Screen, Screened, ScreenResult
from ._types import (
    ExplainedCandidate,
    ExplainedSection,
    ExplainedTurn,
    MemoryContext,
    MemoryItem,
    RecalledTurn,
    Scope,
    SearchExplanation,
)
from .mongo import MongoStore
from .postgres import PostgresStore
from .stores import InMemoryStore, MemoryStore, SQLiteStore

__all__ = [
    "AddedTurns",
    "ExplainedCandidate",
    "ExplainedSection",
    "ExplainedTurn",
    "Finding",
    "HistoryImportError",
    "ImportLimits",
    "ImportReport",
    "ImportedSession",
    "InMemoryStore",
    "Memory",
    "MemoryContext",
    "MemoryItem",
    "MemoryStore",
    "MongoStore",
    "PostgresStore",
    "RecalledTurn",
    "SQLiteStore",
    "Scope",
    "Screen",
    "ScreenResult",
    "Screened",
    "SearchExplanation",
    "import_history",
]
