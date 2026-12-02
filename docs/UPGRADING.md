# Upgrading from 0.12 to 1.0

1.0 is the first release with a stable public API: from 1.0.0, nothing stable in it breaks before 2.0 (see
[API stability](API_STABILITY.md)). Most code written for 0.12 runs on 1.0 unchanged.

This page lists every change from 0.12.0 to 1.0 that can break code or that changes a default, and every name that
left a module's `__all__`, with where to import it from now. [CHANGELOG.md](../CHANGELOG.md) has the full list of
changes, including everything that is new.

## Try the release candidate

`pip install llmslim` installs 0.12.0 until 1.0.0 is released. The release candidate, 1.0.0rc1, comes first; from then
until 1.0.0, only fixes go in. pip installs a release candidate only when you ask for one:

```bash
pip install "llmslim==1.0.0rc1"               # exactly the release candidate
pip install "llmslim[mcp,server]==1.0.0rc1"   # with extras, as usual
pip install --pre llmslim                     # the newest release, release candidates included
```

Prefer the pinned form: `--pre` lets pip pick pre-releases of every package it installs, not only llmslim's. An MCP
client can run the release candidate with `uvx --from "llmslim[mcp]==1.0.0rc1" llmslim mcp`. The plugins, the
extensions and the one-click install links in the README stay on 0.12.0 until 1.0.0.

These commands work once 1.0.0rc1 is on PyPI. Until then, the main branch is what will become it:
`pip install "llmslim @ git+https://github.com/Thanatos9404/llmslim"` (it reports its version as 0.12.0). Please
[open an issue](https://github.com/Thanatos9404/llmslim/issues) for anything that breaks.

## Checklist

| If your code or setup | What changed | What to do |
|---|---|---|
| runs on Python 3.9 | 1.0 needs Python 3.10 or newer | [Python 3.10 or newer](#python-310-or-newer) |
| compares `Memory.search` text with recorded output | a session's date is shown once | [A session's date is shown once](#a-sessions-date-is-shown-once) |
| expects `Memory.search`, `POST /v1/memories/search` or `recall` to fill the budget, or to return something for every question | only turns that bear on the question are returned; the context can be short or empty | [Search returns only what bears on the question](#search-returns-only-what-bears-on-the-question) |
| reads the requests or preferences sections of `Memory.search` text line by line | a later turn on the same subject can follow each item | [Output that changes](#output-that-changes) |
| imports a helper, constant or re-exported name from an integration module, `llmslim.mcp` or `llmslim.server`, or uses `from ... import *` | some names left `__all__` | [Names that left `__all__`](#names-that-left-__all__) |
| stores passwords, PINs, one-time codes, card numbers or API keys with `Memory.add`, or checks that stored text equals what was sent | they are stored as `[REDACTED:<kind>]` | [Credentials are masked before they are stored](#credentials-are-masked-before-they-are-stored) |
| stores trace ids or compares `planner_version` with a constant | `planner_version` is the release | [The planner version is the release](#the-planner-version-is-the-release) |
| reaches a keyless `llmslim serve` or `llmslim proxy` by a name other than this machine's | it answers 403 | [Keyless servers answer only to this machine](#keyless-servers-answer-only-to-this-machine) |
| handles errors from `llmslim serve` | a database outage is a 503, other failures a JSON 500 | [Errors from the servers](#errors-from-the-servers) |
| stores more than 1,000 messages in one `POST /v1/memories` | it answers 400 and stores nothing | [Errors from the servers](#errors-from-the-servers) |
| runs Claude Code through `llmslim wrap claude` or `llmslim proxy` | tool output is counted in Claude's tokens and the default thresholds are doubled, so the same output is shortened; `--min-tokens` and `--min-keep` you set yourself now mean Claude's tokens | [Token counts for Claude](#token-counts-for-claude) |
| sends LLMSlim's output to a Claude model | nothing changes until you name the model; then a budget holds less text | [Token counts for Claude](#token-counts-for-claude) |
| sends a Claude model name through the chat endpoint of `llmslim serve` | the memory budget is counted in Claude's tokens | [Token counts for Claude](#token-counts-for-claude) |
| passes `model=` to `count_tokens` | the name now chooses the counter; 0.12 ignored it | [Token counts for Claude](#token-counts-for-claude) |
| calls `fit` on text that compression can't shrink | the result is cut to the budget | [Fit stays within about 2% of its budget](#fit-stays-within-about-2-of-its-budget) |
| calls `fit` on JSON | JSON with a list comes back as one compact line per item, not as a cut of the JSON text | [Fit reads JSON](#fit-reads-json) |
| imports from `llmslim._fit`, `llmslim._tool_output` or `llmslim._json_output` | the functions are public in `llmslim` | [Tool-output functions are public](#tool-output-functions-are-public) |
| catches `psycopg_pool.PoolTimeout` when a `postgresql://` store can't reach its server | psycopg's own error, within 10 seconds | [An unreachable Postgres fails sooner](#an-unreachable-postgres-fails-sooner) |

## Python 3.10 or newer

1.0 requires Python 3.10. Python 3.9 reached its end of life in October 2025, and the MCP server and most framework
extras already needed 3.10. On Python 3.9, pip keeps installing 0.12.0, so nothing breaks by surprise. The extras lose
their `python_version` markers.

Python 3.10 itself reached its end of life in October 2026. 1.0 still supports it, but when 1.0.0rc1 was prepared
(November 2026), `pip-audit` found advisories in three dependencies whose fixes need Python 3.11 or newer, so on 3.10
pip installs a release without the fix:

| Package | Newest release for Python 3.10 | Fixed in (Python 3.11+) | Pulled in by the extras |
|---|---|---|---|
| dnspython | 2.8.0 | 2.9.0 | `mongodb` |
| filelock | 4.1.0 | 4.2.1 | `semantic`, `transformers-cache` |
| pillow | 12.3.0 | 13.0.0 | `llamaindex`, `gptme` |

`all` includes `mongodb`, `semantic` and `llamaindex`, so it pulls in all three. The base install doesn't. If you use
these extras, run Python 3.11 or newer ([SECURITY.md](../SECURITY.md#python-310)). A 1.x minor release may drop
Python 3.10, as [API stability](API_STABILITY.md#what-a-version-number-promises) allows for a Python version past its
end of life; the CHANGELOG will say so first.

## A session's date is shown once

`Memory(date_format=...)` now defaults to `None`. When `Memory.search` selects from a long history, the first kept
turn of a session shows its full stamp, and so does a later turn whose time differs from the one shown last in its
session. Any other kept turn used to repeat the date, `[2026-10-17] assistant: ...`; it now shows `assistant: ...`
alone, under the stamp above it. The repeated date was most of each kept turn's label, so more turns fit. A history
that fits the budget whole still shows the full stamp on every turn.

To get the 0.12 labels back, pass the old default, with `fill=True` for the filled budget of 0.12 (next section).
The turns selected can still differ from 0.12's: search now charges each kept turn what it adds to the context, so
more turns fit in the same budget (see the CHANGELOG).

```python
from llmslim.memory import Memory
from llmslim.memory.compat import Mem0Memory

memory = Memory("memory.db", date_format="%Y-%m-%d", fill=True)
mem0_style = Mem0Memory("memory.db", date_format="%Y-%m-%d")  # it passes the option on to Memory
```

`llmslim serve` and `llmslim mcp` use the default, so the `text` they return changes the same way; they have no option
for it. Stored text still can't pass for a label: where a label can be the role alone, a line in a code block or table
that starts with `user:`, `assistant:`, `system:` or `tool:` is indented by two spaces. With a `date_format` string,
only dated lookalikes are indented, as in 0.12.

## Search returns only what bears on the question

When a history does not fit the budget, 0.12 filled the budget: after the turns that matched the question, what was
left went to the remaining turns, the ones that shared nothing with it included. An off-topic question came back with
a full block of unrelated conversation, and whatever was in it went into the prompt.

In 1.0, `Memory.search` keeps a turn only when it bears on the question: it shares a word with it, it is in a session
where another turn does, it shares a word with the best matches, or it is the user's later statement on the subject
of the best match. So:

- the context can be shorter than the budget;
- a question that matches nothing, or has nothing to match on ("And then?"), gets an empty context:
  `context.text == ""`, `context.turns == ()`, `context.tokens == 0`. Check for it before adding a history section
  to a prompt. 0.12 returned the most recent turns for a question with nothing to match on;
- "What's X?" no longer matches every turn that says "What's": contractions are split at the apostrophe and their
  parts are common words, which are not matched. A possessive now matches the name ("Caroline's" and "Caroline").
  This also changes, slightly, which sentences `compress(..., query=...)` and `fit` keep for a query with an
  apostrophe in it.

A history that fits the budget is still returned whole, whatever the question. The standing requests, preferences
and conflicts sections and summaries are unchanged.

What to do:

| You want | Do this |
|---|---|
| the 0.12 behaviour | `Memory(..., fill=True)`, or `fill=True` on one `search`. Over HTTP, `"fill": true` in the request, or start the server with `llmslim serve --fill`. For MCP, `llmslim mcp --fill`. With `fill=True`, search selects exactly what it selected before the option existed. |
| a stricter cut | `min_relevance`, from 0 to 1: a turn is kept only when it scores at least that share of the best match. It costs recall ([the figures](MEMORY.md#only-what-bears-on-the-question)). |
| the same rule for a short history | `min_relevance=0`: a history that fits is selected from too. |
| more room for an agent's task log | store its lines as `tool` turns and pass `shares={"user": 0.4, "tool": 0.3}` ([shares](MEMORY.md#shares-of-the-budget)). |

On development data (LongMemEval-S and LoCoMo, no model in the loop) the new default keeps the labelled evidence as
often as 0.12 did, within one or two questions: 90.9% and 95.8% of LongMemEval questions at 2,500 and 10,000 tokens
(0.12's behaviour: 90.6% and 95.8%), and 80.0% and 93.9% of LoCoMo questions (80.0% and 94.3%). It is not a privacy
filter: a question that shares everyday words with a long history still gets a nearly full budget.

The `recall` tool of `llmslim mcp` now answers "No stored message matches the question within the N-token budget"
when nothing is returned (it said "No stored message fits the N-token budget").

## Credentials are masked before they are stored

**What changed.** In 0.12, `Memory.add` stored every turn exactly as given. In 1.0 each turn goes through a screen
first, and the default screen replaces credentials and card numbers with `[REDACTED:<kind>]`: API keys and tokens,
private key blocks, a password or PIN after its label ("the wifi password is ...", "ATM PIN is 4821"), a one-time
code ("your verification code is 482913") and a card number that passes the Luhn check. The rest of the turn is
stored as said. The same default applies to `Memory.update`, `Mem0Memory`, `llmslim serve` (the chat endpoint
included) and the `remember` tool of `llmslim mcp`.

**Why.** A memory is read back into prompts that go to a model provider, and it sits in a database file. An
evaluation of LLMSlim inside an agent found planted passwords and card numbers stored and recalled as said, and the
integrator had to write a guard in front of every `add`. That guard is now the default.

**What does not change.** Text with none of these values is stored byte for byte as before. Personal identifiers
(national and tax ids, bank details) are not masked unless you ask. Turns already in a store are not touched.
`Memory.add` still returns a list of the stored turns; it now also has `screened`, which says what was masked.

**What to do.**

- Nothing, if your app should not keep credentials. Check `added.screened` (or `"screened"` in the answer to
  `POST /v1/memories`) if you want to tell the user that something was masked.
- To store text exactly as 0.12 did: `Memory(..., screen=False)`, `llmslim serve --screen off`,
  `llmslim mcp --screen off`, or `LLMSLIM_SCREEN=off`.
- To keep one kind, for an assistant that is asked to remember the wifi password, take it out of the set:
  `Memory(..., screen=Screen(mask=Screen.DEFAULT - {"password"}))`.
- To mask more, or to refuse turns: `Screen(mask=Screen.DEFAULT | Screen.PERSONAL)`, `Screen(refuse={"card"})`, or a
  function of your own. See [Screening what is stored](MEMORY.md#screening-what-is-stored).
- To screen turns stored by 0.12: `for item in memory.get_all(user_id=...): memory.update(item.id, item.content)`.
- Re-record any test that stores one of these values and compares the stored text, or use a value that is not a
  credential.

The screen is pattern matching. It is a safety net, not a guarantee that no secret is stored, and it can mask a value
that was not a secret (a literal password in a code sample, say). `added.screened` says where.

## Names that left `__all__`

From 1.0, a module's public names are exactly those in its `__all__` ([API stability](API_STABILITY.md#internal)).
Before 1.0 froze them, the names below left the `__all__` of a public module. For `llmslim.mcp`,
`llmslim.integrations.openai_agents` and `llmslim.tokens`, which had no `__all__` in 0.12, that means the LLMSlim
names a star import used to bring; `llmslim.tokens` lost none.

- **Every one of them still imports from where it did.** `from module import name` works as in 0.12, and a star import
  (`from module import *`) no longer brings it.
- **Four of them warn.** `DEFAULT_TEXT_LIMITS`, `TEXT_GUARD_PREFIX`, `DEFAULT_DOCUMENT_LIMITS` and
  `DOCUMENT_GUARD_PREFIX`, imported from `llmslim.integrations.sarvam`, raise a `DeprecationWarning` that names the
  module that defines them. They keep working until 2.0.
- **Where a name is public in another module,** the table says so: import it from there. A name marked internal has no
  stability promise and may change in any release; copy the value or the helper if you depend on it.

### `llmslim.integrations.sarvam`

| Name | In 1.0 | Import it from |
|---|---|---|
| `DEFAULT_TEXT_LIMITS`, `TEXT_GUARD_PREFIX` | deprecated here: warns until 2.0 | `llmslim.integrations.sarvam_text` (internal) |
| `DEFAULT_DOCUMENT_LIMITS`, `DOCUMENT_GUARD_PREFIX` | deprecated here: warns until 2.0 | `llmslim.integrations.sarvam_documents` (internal) |
| `CHAT_GUARD_PREFIX`, `DEFAULT_CHAT_LIMITS`, `sarvam_chat_cost_inr` | internal | `llmslim.integrations.sarvam`, as before |

The warning reads:

```text
DeprecationWarning: llmslim.integrations.sarvam.DEFAULT_TEXT_LIMITS is deprecated since llmslim 1.0.0rc1 and will be
removed in 2.0; use llmslim.integrations.sarvam_text.DEFAULT_TEXT_LIMITS instead.
```

The default limits and guard prefixes are what a provider, language tool or document source uses when you pass no
`guard`. To set your own limits, pass `guard=UsageGuard(...)` (public in `llmslim.integrations.sarvam`) rather than
reading the defaults.

### `llmslim.integrations.sarvam_text` and `llmslim.integrations.sarvam_documents`

Internal now, and still importable from the same module:

| Module | Names |
|---|---|
| `llmslim.integrations.sarvam_text` | `DEFAULT_TEXT_LIMITS`, `DEFAULT_TRANSLATE_MODEL`, `IDENTIFY_LANGUAGE_MAX_CHARS`, `TEXT_GUARD_PREFIX`, `TRANSLATE_MAX_CHARS`, `TRANSLITERATE_MAX_CHARS` |
| `llmslim.integrations.sarvam_documents` | `CONTENT_TYPES`, `DEFAULT_DOCUMENT_LIMITS`, `DEFAULT_MAX_FILE_BYTES`, `DOCUMENT_GUARD_PREFIX`, `FILE_TYPES`, `SARVAM_MAX_FILE_BYTES`, `SARVAM_MAX_PAGES_PER_JOB`, `pdf_page_count` |

Both modules keep their documented classes and functions and the result types they return.

### `llmslim.mcp`

`llmslim.mcp` had no `__all__` in 0.12, so a star import brought the names it imported from elsewhere. They still
import from `llmslim.mcp`; their public home is:

| Name | Import it from |
|---|---|
| `ToolSchema`, `ToolSchemaError`, `canonical_json`, `fingerprint_tool_schema`, `from_mcp_tool` | `llmslim.tools` |
| `select_tools` | `llmslim.tools` (experimental) |
| `count_tokens` | `llmslim` or `llmslim.tokens` |
| `EventCallback` | internal: write `Callable[[CatalogEvent], None]` instead |

### `llmslim.integrations.openai_agents`

It had no `__all__` in 0.12 either. It exports `HostInvoker` and `to_openai_agents_tools`; these three still import
from it:

| Name | Import it from |
|---|---|
| `CatalogContextPlan`, `HostToolAdapter`, `OptionalDependencyError` | `llmslim.mcp` |

### `llmslim.integrations.web_search`

It exports `WebSearchSource`, `WebSearchResult` and their errors. These 20 helpers and limits are internal now, and
still importable from it: `Clock`, `DEFAULT_HALF_LIFE_DAYS`, `DEFAULT_MAX_CHARACTERS`, `MAX_CHARACTERS_LIMIT`,
`MAX_SEARCH_LIMIT`, `MAX_TITLE_CHARACTERS`, `MAX_URL_CHARACTERS`, `dedupe_results`, `normalize_score`,
`parse_published_date`, `parse_retry_after`, `recency_score`, `result_item_id`, `result_to_context_item`,
`results_to_context_items`, `sanitize_text`, `utc_now`, `validate_domains`, `validate_query` and `validate_url`.

### `llmslim.server`

It exports `create_app` and `main`, and the experimental `ChatUpstream`. `api_keys_from` and `is_loopback` are
internal now, and still importable from it.

### Implementation modules

`llmslim.planning.planner.PLANNER_VERSION` and `llmslim.planning.progressive.PLANNER_VERSION` left those modules'
`__all__` and still import. Both equal `llmslim.__version__` now ([below](#the-planner-version-is-the-release)).

## The planner version is the release

`PlanMetrics.planner_version` and `ContextTrace.planner_version` (also in a plan's `to_dict()` and in
`llmslim context trace`) were fixed at `"0.7.0"` (`"0.6.0"` for `plan_context`) since 0.7.0, though planner output
changed in later releases. They are now `llmslim.__version__`, read when the plan is made.

`ContextTrace.trace_id` is derived from the envelope and this version, so **the same envelope gets a new trace id in
each release**, 1.0.0rc1 and 1.0.0 included. If you store trace ids to find a plan again, store the release with them;
if you compare `planner_version` with a constant, compare it with `llmslim.__version__`.

## Keyless servers answer only to this machine

A server on 127.0.0.1 is reachable from any web page the user opens: a cross-site request could store a planted
instruction, and DNS rebinding let a page read and delete every memory. So a keyless `llmslim serve` and
`llmslim proxy` now answer only requests whose `Host` names this machine (`localhost`, a `*.localhost` name,
127.0.0.0/8 or `[::1]`), and refuse with a 403 any request whose `Origin` is another site. Clients that send no
`Origin` (curl, the SDKs, agents, the TypeScript client) are not affected.

- **If clients reach a keyless `llmslim serve` by another name** (`host.docker.internal` from a container, say), add
  it with `--allowed-host` (repeatable; `*` for any), `LLMSLIM_ALLOWED_HOSTS` (comma-separated) or
  `create_app(..., allowed_hosts=[...])`.
- **For `llmslim proxy`,** use `--allowed-host`. With `--allow-remote` on another interface, it accepts any name unless
  you set one.
- **Servers with API keys** accept any `Host` as in 0.12, unless you pin names the same way.

`llmslim mcp --transport http`, new in 1.0, follows the same rules ([MCP.md](MCP.md#share-one-memory-across-machines)).

## Errors from the servers

- **A database that is down is a 503.** When Postgres or MongoDB can't be reached, `llmslim serve` answers a 503 with
  `{"error": {"type": "store_unavailable", ...}}` and `Retry-After: 5`, where 0.12 answered a plain-text 500 and logged
  a traceback. It works again by itself once the database is back. The `llmslim mcp` tools fail with "the memory store
  can't be reached right now; try again shortly". Neither shows a host, URL or driver message.
- **Any other failure in a `serve` route is a JSON 500,** `{"error": {"type": "server_error", ...}}`, with the
  traceback in the server's log only. Read `error.type` rather than the message ([SERVER.md](SERVER.md)).
- **Hostile JSON is a 400:** over-deep JSON, values of the wrong type (`"messages": 5`) and out-of-range timestamps,
  which 0.12 answered with a 500, and lone surrogates (`"\ud800"`), which its in-memory store kept. A body nested more
  than 64 levels deep is refused on every Python (`invalid_json`), and so is `NaN` or `Infinity` anywhere in a body,
  which 0.12 stored and then could not send back.
- **Every error is JSON.** A path no route has is a 404 (`"type": "not_found"`) and a method its route doesn't take a
  405 (`"type": "method_not_allowed"`, with `Allow`), where 0.12 answered Starlette's plain-text "Not Found" and
  "Method Not Allowed".
- **At most 1,000 messages per `POST /v1/memories`.** A longer `messages` list is a 400 (`invalid_request`) and
  nothing of it is stored, where 0.12 stored any number that fitted in 1 MB. Send a longer history in several
  requests. `Memory.add` in Python has no such limit, and `llmslim import` writes 500 turns at a time.
- **`Memory.add` refuses a timestamp with no UTC time** (such as `9999-12-31T23:59-01:00`) with a `ValueError`.
- **A store that can't be opened at start** (an unreachable database, a wrong password, a missing extra) ends
  `llmslim serve` and `llmslim mcp` with one line, `could not open the memory store: <error>`, instead of a traceback.
- **`llmslim mcp` needs a real user or agent id.** A blank `--user-id`, `--agent-id`, `LLMSLIM_USER_ID` or
  `LLMSLIM_AGENT_ID` counts as not given, and a server left with neither is a usage error before the database is
  opened. In Python, `build_server` raises `ValueError` for a blank `user_id` or `agent_id`. 0.12 ended in a traceback
  or started a server whose every tool call failed.

## An unreachable Postgres fails sooner

A store opened from a `postgresql://` URL (`Memory("postgresql://...")`, `PostgresStore("postgresql://...")`, and the
`--db` of `llmslim serve`, `llmslim mcp` and `llmslim import`) now connects once before it opens its pool. When the
server can't be reached, it fails within the URL's `connect_timeout`, else libpq's `PGCONNECT_TIMEOUT`, else 10
seconds, and raises psycopg's own error (such as `psycopg.OperationalError`, "connection timeout expired"). 0.12 waited
30 seconds and raised `psycopg_pool.PoolTimeout`, which didn't say why. If you catch `PoolTimeout` around opening the
store, catch `psycopg.OperationalError` too. A pool or connection you pass in is unchanged.

## Fit stays within about 2% of its budget

`POST /v1/context/fit`, the MCP tool `fit_context` and `llmslim.mcp_server.fit_text` return text that already fits
unchanged. Otherwise they compress it towards the budget and accept a result up to 2% over it
(`tokens <= budget * 1.02`). When compression can't get within that (one long code block, say, which compression keeps
whole), the result is cut to the longest head that fits the budget itself. 0.12 returned such text whole, however
far over the budget it was. If you need a hard ceiling, ask for 2% less: a budget of 1,960 for 2,000 tokens.

## Fit reads JSON

`POST /v1/context/fit`, the MCP tool `fit_context` and `fit_text` now check whether a text that is over its budget is
JSON (one object or array, on one line or many). When it is, and it holds a list of three or more items (the document
itself, or a list one or two keys inside it, such as `{"items": [...]}`), the result is no longer a cut of the JSON
text. It is plain text:

```text
JSON list at .items: 300 items, one per line; the 1 related to the call are whole, the others show their short fields.
Around the list: {"kind":"calendar#events","nextPageToken":"CiAKGjB"}
{"id":"evt_0"}
...
{"id":"evt_217","summary":"Dentist appointment with Dr. Mehta","start":"2026-12-22T10:00:00+05:30", ..., "location":"Clinic 4B, Baner Road"}
...
```

- **Every item stays** as one compact line with its short fields. The items related to `query` stay whole.
- **Only when even the compact lines don't fit** are items dropped, from the middle, with a line that says how many
  and names them.
- **The budget holds as before:** at most 2% over, for any input.

0.12 compressed such JSON as text, which for JSON on a single line kept its start and lost what came after. If you
parsed the result of `fit` as JSON: it was not valid JSON before either, once anything was cut.

**Unchanged:** text that is not JSON gives byte for byte what it gave before this change. That includes text that
only starts like JSON, JSON Lines, JSON cut short, a JSON string or number, and JSON without a list of three or more
items. Text that fits its budget comes back as it is, JSON or not. `shorten_tool_output` and the proxy still leave
JSON alone unless `compress_json` is on.

## Tool-output functions are public

`fit_text`, `shorten_tool_output`, `TOOL_HINT`, `shorten_json`, `is_json` and the new `warmup` are exported from
`llmslim` and stable from 1.0 ([API stability](API_STABILITY.md#stable)). If you imported them from the private
modules, change the import. The private paths still work and give the same functions, but they are internal and can
move in any release:

```python
# before
from llmslim._fit import fit_text
from llmslim._tool_output import TOOL_HINT, shorten_tool_output
from llmslim._json_output import is_json, shorten_json

# 1.0
from llmslim import TOOL_HINT, fit_text, is_json, shorten_json, shorten_tool_output, warmup
```

Two edges are now defined. `shorten_json` raises `ValueError` for a budget that is not positive, as `fit_text` does.
`shorten_tool_output` never raises for a `keep_ratio` or `min_keep` of zero or less: it aims for one token.

## Token counts for Claude

0.12 counted every token with tiktoken's `cl100k_base` (or about 4 characters per token without tiktoken) and its
docs called that a close match for Claude. It is not: in one measurement on `claude-haiku-5-5`, a prompt held 1.4
to 1.9 times the tokens `cl100k_base` counted, so a budget of 2,000 could put well over 3,000 real tokens in a Claude
prompt. 1.0 can count per model ([token budgets](../README.md#5-token-budgets-for-the-model-you-use)).

**What stays the same.** Without a model name or a counter, every count and every budget is what it was.
`compress`, `Memory.search`, `fit_text`, `llmslim serve` and `llmslim mcp` do not guess the model.

**What changes without you asking:**

- **`count_tokens(text, model=...)` uses the name.** 0.12 accepted `model` and ignored it. Now a name with `claude`
  or `anthropic` in it gets the Claude estimate (a larger number), and `gpt-4o`, `gpt-4.1`, `gpt-4.5`, `gpt-5` and
  later, the `o` series, `chatgpt-*`, `codex*` and `gpt-oss` get tiktoken's `o200k_base` (a slightly different
  number). Any other name, `gpt-4`, `gpt-3.5` and Gemini included, counts as before. Drop the argument to keep the
  old number.
- **`llmslim wrap claude` and `llmslim proxy` count as Claude does, and cut where they did.** The same text
  counts about twice as much, so the defaults are doubled to keep the cut-off of 0.12: `--min-tokens` is 3000
  (it was 1500) and `--min-keep` is 2000 (it was 1000). The proxy shortens the same output it did, and the
  published Claude Code benchmark still describes the default. Two things do change:
  - a `--min-tokens` or `--min-keep` you pass yourself, or a `Policy(min_tokens=..., min_keep=...)` in Python, is
    now in Claude's tokens: double the number to keep the cut-off you had;
  - the notes at the top of a shortened output and `llmslim proxy stats` show about twice the numbers for the
    same text ([PROXY.md](PROXY.md#how-tokens-are-counted)).
- **The chat endpoint of `llmslim serve` counts its memory budget in Claude's tokens** when the request's `model`
  is a Claude model. For a Claude model reached through an OpenAI-compatible gateway, `--memory-budget 1000` now
  adds less recalled text. Other models are counted as before.

**What changes when you name the model** (`token_counter="claude-sonnet-4-5"` in Python, `--model` on
`llmslim serve` and `llmslim mcp`, `"model"` in a search or fit request or a `recall` or `fit_context` call):

- **A budget holds fewer characters.** The Claude count is an estimate that runs high on ordinary English text,
  on purpose, so that a budget is not exceeded: about 1.9 times the `cl100k_base` count. A search with `budget=2000`
  returns about half the text it returned in 0.12, and that text is within 2,000 of Claude's tokens where the old
  one was not. Raise the budget if you had sized it by trial against the old count.
- **Token numbers are in that counter's tokens:** `context.tokens`, `context.history_tokens`,
  `CompressionResult.original_tokens` and `compressed_tokens`, and `token_counter_used` reads `"claude-estimate"`.
- **Search output differs** from the default count's, since less fits. Re-record tests that compare it.

The estimate is not a bound: it was not measured on source code, on text outside the Latin alphabet or on other
Claude models. Where the exact number matters, pass a function of your own as `token_counter`.

The warning that tiktoken is unavailable is still logged once per process; `LLMSLIM_QUIET_TOKENIZER=1` now turns it
off.

## Output that changes

Which turns `Memory.search` keeps, and the text it returns, is output content, which a release may improve
([API stability](API_STABILITY.md#what-a-version-number-promises)). Besides the date labels above, in 1.0:

- **Each kept turn is charged what it adds to the context,** so more turns fit at the same budget. (Whether the
  budget is filled at all is now an option: see
  [Search returns only what bears on the question](#search-returns-only-what-bears-on-the-question).)
- **Short replies come in with their session.** In a conversation between two people stored as `user` and
  `assistant`, a reply short enough to be one window inherits its session's relevance, as a user turn does.
- **A correction comes with what it corrects.** The strongest match brings along the user's later turns on its
  subject. In the requests and preferences sections, an item can be followed by what the user said later on its
  subject, on a line of its own: `  - [date] later: ...`. That later turn is not listed in `context.requests` or
  `context.preferences`. A stated change ("I no longer ...", "I switched to ...") now counts as a preference.
- **Stored text can't pass for a turn.** A stored line that looks like a turn label is indented by two spaces after a
  code block too, and in a history that fits the budget whole. `context.turns` and the stored text are unchanged.

Re-record any test that compares search output byte for byte.

## What does not change

- **Stored memory.** SQLite files and Postgres tables written by 0.12 open in 1.0 as they are.
- **Signatures.** Apart from the `date_format` and `screen` defaults, every change to a public signature adds a
  keyword with a default: `Memory.search(..., explain=False, token_counter=None,
  fill=None, min_relevance=None, shares=None)`,
  `Memory(..., token_counter=None, screen=True, fill=False, min_relevance=None, shares=None)`, `Memory.add(..., screen=None)`, `Memory.update(..., screen=None)`,
  `compress(..., token_counter=None)`, `ContextCompressor(..., token_counter=None)`, `MemoryContext.explanation`
  and `create_app(..., allowed_hosts=None, chat=None)`. `Memory.add` returns an `AddedTurns`, which is a list of the
  stored turns as before.
- **MCP.** The tools of `llmslim mcp`, their output schemas and their hints are unchanged. `recall` and
  `fit_context` gain one optional input, `model`. The text `remember` answers with says when a value was masked.
- **HTTP and the command line.** Every route, request field and flag of 0.12 is still there. 1.0 adds routes, fields
  and flags, and eight `LLMSLIM_*` environment variables.

Some of what 1.0 adds is experimental and may change in a minor release: `llmslim proxy` and `llmslim wrap`, the chat
endpoint of `llmslim serve`, and `llmslim mcp --transport http` ([API stability](API_STABILITY.md#experimental)).
