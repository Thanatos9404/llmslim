# Changelog

All notable changes to `llmslim` will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [1.0.0] - 2026-12-24

The first release with a stable public API (`docs/API_STABILITY.md`). This section covers everything since 0.12.0;
1.0.0rc1 was its release candidate. Since then the Hermes integration has stopped counting reasoning as
fixed overhead and now preserves history when the available budget is zero.

### Upgrading from 0.12
Most code runs unchanged. These can break code or change a default; `docs/UPGRADING.md` covers each one, with what to
do, and every name that left an `__all__` with where to import it from now.
- **Python 3.10 or newer** (see Breaking). Python 3.10 is past its end of life too, and three dependencies of the
  `mongodb`, `semantic`, `transformers-cache`, `llamaindex` and `gptme` extras have security fixes only for Python
  3.11 and newer (`SECURITY.md`).
- **`Memory.search` shows a session's date once:** `date_format` defaults to `None`. `date_format="%Y-%m-%d"` gives
  the 0.12 labels back. The turns it selects can still differ from 0.12's, because search now charges each kept turn
  exactly, so more turns fit (see Fixed).
- **`Memory.search` returns only what bears on the question.** It no longer tops the budget up with turns that share
  nothing with the question, so a context can be shorter than its budget, and empty for a question that matches
  nothing. `fill=True` gives the 0.12 behaviour back (`"fill": true` over HTTP, `--fill` on `llmslim serve` and
  `llmslim mcp`). A history that fits the budget is still returned whole (see Changed).
- **Smaller `__all__` lists.** Helpers and constants of `llmslim.server`, `llmslim.integrations.web_search` and the
  Sarvam modules are internal, and a star import from `llmslim.mcp` or `llmslim.integrations.openai_agents` brings
  only their own names. Every name still imports where it did; four Sarvam constants imported from
  `llmslim.integrations.sarvam` warn (see Deprecated).
- **`Memory.add` masks credentials and card numbers before it stores a turn** (`screen=True`, the default): a
  password or PIN after its label, a one-time code, a card number, an API key or a private key is stored as
  `[REDACTED:<kind>]`. `Memory(screen=False)`, `--screen off` or `LLMSLIM_SCREEN=off` store text as 0.12 did (see Added).
- **`planner_version` is the release,** so trace ids change with each release.
- **A keyless `llmslim serve` or `llmslim proxy` answers only to this machine.** Other host names and other web sites
  get a 403; add names with `--allowed-host`. Servers with keys are unaffected.
- **Errors from `llmslim serve`:** a 503 (`store_unavailable`, `Retry-After: 5`) when Postgres or MongoDB is down, and
  a JSON 500 (`server_error`) for any other failure. `POST /v1/memories` takes at most 1,000 messages (see Security).
  A body with `NaN` or `Infinity`, or nested more than 64 levels deep, is a 400, and an unknown path or method is a
  JSON 404 or 405 (see Fixed).
- **`llmslim mcp` refuses a blank user or agent id** at start, and `build_server` raises `ValueError` for one (see
  Fixed).
- **An unreachable Postgres fails within 10 seconds with psycopg's own error,** not `psycopg_pool.PoolTimeout` after
  30 seconds (see Fixed).
- **`Memory.search` brings a correction along with what it corrects.** A request or preference can be followed by a
  `  - [date] later: ...` line (see Fixed).
- **`fit` stays within about 2% of its budget for any text,** and cuts text that compression can't shrink that far.
- **`fit` reads JSON.** JSON with a list comes back as one compact line per item, not as a cut of the JSON text
  (see Changed). Text that is not JSON is fitted exactly as before.
- **Token counts for Claude.** Nothing changes until a model is named, with three exceptions:
  `count_tokens(text, model=...)` now uses the name it used to ignore, `llmslim wrap claude` and `llmslim proxy`
  count tool output in Claude's tokens (their defaults are doubled, so they cut where they did; a `--min-tokens`
  or `--min-keep` of your own now means Claude's tokens), and the chat
  endpoint counts its memory budget in Claude's tokens for a Claude model. With a Claude model named, a budget holds
  about half the text (see Fixed).

### Breaking
- **Python 3.10 or newer is required.** Python 3.9 is no longer supported: it reached end of life in October 2025,
  and the MCP server and most framework extras already needed 3.10. `requires-python` is `>=3.10`, CI no longer runs
  on 3.9, and Ruff and mypy check against 3.10. On Python 3.9, pip keeps installing 0.12.0. No public API changes.
  - The extras lose their `python_version >= '3.10'` markers, and `mongodb` drops a dead pin for Python 3.8.

### Added
- **`Memory.add` screens what it stores** (`llmslim.memory.Screen`). 0.12 stored every turn as given, and the only
  redactor ran on import and knew API keys and tokens. An evaluation of LLMSlim inside an agent planted a password, a
  card number and two id numbers in chat history, found all of them stored and recalled, and had to put a guard in
  front of every `add`. Now every turn goes through a screen before it is stored:
  - **By default credentials and card numbers are masked.** `Memory(screen=True)` replaces each value it recognises
    with `[REDACTED:<kind>]` and keeps the label and the rest of the turn: a password after its label
    (`password: x`, "the wifi password is x"), a PIN, a one-time code ("your verification code is 482913", "the code
    is 482913"), a card number (Luhn checksum and a card network's prefix and length), and the keys, tokens and
    private key blocks the import redactor already knew.
  - **Personal identifiers are opt-in:** `Screen(mask=Screen.DEFAULT | Screen.PERSONAL)` adds US Social Security
    numbers, Aadhaar (Verhoeff check), PAN, GSTIN (check character), IBAN (mod-97), IFSC, SWIFT/BIC, UPI handles and
    labelled bank account numbers. `Screen.ALL` adds any run of nine or more digits.
  - **Mask or refuse.** `Screen(refuse={...})` keeps a turn that holds one of those kinds out of memory. `screen` also
    takes a function of the text that returns the text to store, `None` to refuse, or a `ScreenResult`.
  - **The caller is told what happened.** `Memory.add` returns an `AddedTurns`, a list of the stored turns as before,
    whose `screened` has a `Screened` for each message changed or refused: its index, the stored id, and a `Finding`
    (kind, start, end in the text as given) per value. Nothing in it holds a value, so it can be logged.
    `Memory.update` screens new text too, and raises `ValueError` when the screen refuses it.
  - **Every writer.** `Mem0Memory(screen=...)`; `llmslim serve --screen default|personal|all|off` (or
    `LLMSLIM_SCREEN`), where `POST /v1/memories` answers with `"screened"` when something was masked or refused and no
    request can turn the screen off; `llmslim mcp --screen`, where `remember` tells the model the kind and never the
    value; and `llmslim import --screen`, with `import_history(redact=...)` taking the same options.
  - **Precision.** Each kind needs a label, a fixed prefix or a checksum. 16-digit numbers that fail the Luhn check,
    dates, versions, hashes, UUIDs, postal codes, "error code is 100500", `password: str` and `password = args` are
    left alone; `tests/test_memory_screen.py` holds the cases. Every pattern takes linear time
    (`tests/test_security_dos.py`).
  - **It is a safety net, not a guarantee.** The screen is pattern matching with no model call. A secret in a shape
    it does not know, or one that reads like ordinary words, is stored as given; metadata and turns already stored
    are not screened. `docs/MEMORY.md` (Screening what is stored) lists every kind and every limit.
  - **Behaviour change:** text that holds one of the default kinds is no longer stored word for word.
    `Memory(screen=False)`, `--screen off` or `LLMSLIM_SCREEN=off` restore that; `docs/UPGRADING.md` has the details.
  - New in `llmslim.memory`: `Screen`, `ScreenResult`, `Screened`, `Finding` and `AddedTurns`. New keyword
    `screen` on `Memory`, `Memory.add` and `Memory.update`; `Memory.add` is annotated as returning `AddedTurns`
    (a `list` subclass). New flag `--screen` on `llmslim serve`, `llmslim mcp` and `llmslim import`, and the
    environment variable `LLMSLIM_SCREEN`. The public API snapshot and the API reference are regenerated.
- **Token counting per model, and counters of your own.** `count_tokens(text, model=...)` counts the way the
  model's family does, and everything that takes a token budget can be told how to count.
  - **Which counter a name gets** (`token_counter_for(model)`): a name with `claude` or `anthropic` in it gets
    LLMSlim's Claude estimate; `gpt-4o`, `gpt-4.1`, `gpt-4.5`, `gpt-5` and later, the `o` series, `chatgpt-*`,
    `codex*` and `gpt-oss` get tiktoken's `o200k_base` (the default count when it can't be loaded); every other
    name, `gpt-4`, `gpt-3.5`, Gemini and unknown names included, counts as before. Case and provider prefixes
    (`openai/`, `anthropic/`, `azure/`, `ft:`) are ignored, and an unknown name never raises.
  - **`token_counter`**, a model name or a function from text to a number of tokens, on `compress`,
    `ContextCompressor` and its `compress`, `compress_documents`, `compress_chat_messages`, `Memory`,
    `Memory.search`, `fit_text` and the proxy's `Policy`. An argument wins over the object's own counter, which
    wins over a block's.
  - **`use_token_counter(counter)`** sets the counter for everything run inside its `with` block, in that thread
    or task: the context planner, the runtime and the framework integrations, which take no argument of their
    own.
  - **`--model`** on `llmslim serve` and `llmslim mcp`; an optional **`model`** field on
    `POST /v1/memories/search` and `POST /v1/context/fit` (the response then says how it counted, in
    `token_counter`; a `model` that is not a name of at most 200 characters is a 400); an optional `model` input
    on the MCP tools `recall` and `fit_context`.
  - `CompressionResult.token_counter_used`, the planner's `token_counter` and `get_active_token_counter_name()`
    can now read `"claude-estimate"`, `"tiktoken:o200k_base"` or `"custom"`.
  - Counts that `Memory.search` caches are kept per counter, so two counters never see each other's numbers,
    from any number of threads. A cached count with the default counter costs about 50 ns more than before.
  - New names: `token_counter_for`, `use_token_counter` and `TokenCounter`, in `llmslim` and `llmslim.tokens`.
    The public API snapshot and the API reference are regenerated.
- **`LLMSLIM_QUIET_TOKENIZER=1` turns off the warning that tiktoken is unavailable.** It was already logged once
  per process; that now holds when several threads reach the fallback together. `true`, `yes` and `on` work too.
- **`llmslim mcp --transport http` shares one memory across machines.** The MCP server also speaks MCP's Streamable
  HTTP transport, so the clients on a laptop, a desktop and a CI runner can use one memory. It follows
  `llmslim serve`:
  - every request needs `Authorization: Bearer <key>` (`--api-key`, `LLMSLIM_MCP_API_KEYS`), compared in constant
    time against every key. `llmslim serve`'s `LLMSLIM_API_KEYS` reach every user, so they are not read, and a key
    in both gets a warning. A missing or wrong key is a 401 with `WWW-Authenticate: Bearer`, and the key is never
    logged or echoed. Without a key, the server refuses any interface but loopback;
  - without a key, it answers only requests addressed to this machine by name that no other web page sent, so DNS
    rebinding and cross-site requests get a 403. `--allowed-host` and `LLMSLIM_ALLOWED_HOSTS` add names, or pin them
    on a server with keys;
  - one server holds one scope, the `--user-id` and `--agent-id` it was started with, and every key reaches that
    scope and nothing else. No tool takes a user or agent id, as over stdio. For several people, run one server
    each; they can share a database;
  - it is stateless and answers in JSON, so it runs behind any reverse proxy or load balancer, and a restart doesn't
    break connected clients. Bodies are capped at 1 MB (413), malformed JSON-RPC is a 400, `GET /healthz` answers
    without a key, and requests still running at shutdown get 10 seconds to finish;
  - `--host` (`LLMSLIM_MCP_HOST`, default 127.0.0.1), `--port` (`LLMSLIM_MCP_PORT`, default 8000) and `--path`
    (default `/mcp`). The startup line prints the URL and the scope, never a key.

  stdio stays the default and is unchanged; the HTTP options are refused with it. `docs/MCP.md` shows the setup
  behind TLS, the client configuration for Claude Code, VS Code and Cursor, and who can read whose memory. The HTTP
  transport is experimental in its first release (`docs/API_STABILITY.md`).
- **An OpenAI-compatible chat endpoint in `llmslim serve` that adds memory to any client (experimental).** Start the
  server with `--upstream-url` (an OpenAI-compatible base URL) and the upstream's key in `LLMSLIM_UPSTREAM_API_KEY`,
  and `POST /v1/chat/completions` works with any client that takes an OpenAI base URL: the OpenAI SDKs, and voice
  platforms with a custom LLM setting. `docs/SERVER.md` has curl, SDK and voice-platform examples.
  - **Scope** comes from `X-LLMSlim-User-Id` (or the request's `user` field), `X-LLMSlim-Agent-Id` and
    `X-LLMSlim-Session-Id`. Without a user or agent id, memory is not touched and the request passes through.
  - **Recall:** the latest user message searches the user's memory within `--memory-budget` tokens (default 1000),
    and what it finds goes in one user message just before that message, framed as data in an untrusted
    `<llmslim_context>` block. Turns the request already carries are left out. Nothing the client sent is edited or
    reordered, but the recalled message isn't in the history the client re-sends, so each request misses the prompt
    cache on its last turn. `--store-only` (or `X-LLMSlim-Memory: store-only`) keeps every request byte-identical.
  - **Storage:** after a successful answer, the new user turn and the reply's text are stored word for word, once.
    Nothing is stored when the upstream fails or a stream breaks off. When the client goes away mid-stream (a voice
    caller talking over the reply), the user turn is stored without the reply, and a retry of that request within 10
    minutes doesn't store it again.
  - **Streams** pass through chunk by chunk. The upstream connection is closed however a stream ends.
  - **Security:** the upstream is fixed by the server, so no request field or header can redirect it, and redirects
    are not followed. The client's key is never forwarded, and the upstream's key never reaches answers, errors or
    logs. Memory failures never fail the call.
  - `GET /v1/models` lists the upstream's models. The `server` extra now installs httpx.
- **`Memory.search(..., explain=True)` says why each turn was kept, cut or left out.** The context carries an
  `explanation` (`SearchExplanation`), built from what the search decided:
  - for every stored turn of the scope, those outside the time window included: its pool, `status` (`kept`,
    `clipped` or `dropped`) and `reason`, the tokens its block takes in the text and its share of the budget;
  - for every candidate a turn had (a user turn, a reply's windows, a summary's opening): its rank and score in its
    pool, its size and what became of it;
  - for each section (standing requests, preferences, conflicts): whether it is shown and why not, its cap, and
    every statement it weighed, best first;
  - the reasons are concrete: over the budget, over its pool's share, a duplicate, outside the time window, dropped
    at the exact count, cut by the last resort, and so on. `docs/MEMORY.md` lists them all.

  Each block is counted on the returned text, so with tiktoken the turns' and sections' tokens add up to the
  context's count exactly; any remainder (with the 4-characters-per-token estimate) is `unattributed_tokens`. The
  explanation names turns by id and never repeats their text. `to_dict()` gives JSON and `from_dict()` reads it back.
  With `explain` off, the default, the output is byte-for-byte what it was and no extra work is done:
  `tests/fixtures/memory_search_golden.json` pins 30 searches recorded before the change. `ExplainedTurn`,
  `ExplainedCandidate` and `ExplainedSection` are exported from `llmslim.memory` with `SearchExplanation`.
  - `llmslim serve` takes `"explain": true` on `POST /v1/memories/search` and adds `explanation` to the response.
    The `recall` tool of `llmslim mcp` and `Mem0Memory` are unchanged.
- **`llmslim import`: bring your chat history into memory in one command** (`llmslim.memory.import_history` in
  Python). It reads Claude Code transcripts (`~/.claude/projects`, the default), ChatGPT and Claude.ai data exports
  (the zip as downloaded, its folder or `conversations.json`), a Mem0 export (`get_all` output or a list of
  memories) and generic JSONL, or tells them apart with `auto`. Each message is stored verbatim under its original
  time, one session per transcript or conversation, with no model call. See `docs/IMPORT.md`.
  - **Only what was said.** User and assistant text by default. Thinking is never imported, tool calls and results
    only with `--include-tool-output`. ChatGPT conversations follow `current_node`, the thread you saw last, not the
    branches you left. Mem0 memories keep their own `user_id`, `agent_id` and `run_id`, so `Mem0Memory` filters find
    them.
  - **Idempotent.** Turn ids come from the source's message ids (or, without them, a content hash per session), so
    importing again stores only what is new. `--dry-run`, `--since`/`--until`, `--limit`, `--strict`, `--json`.
  - **Untrusted input.** JSONL is streamed line by line and `conversations.json` one conversation at a time. Files,
    records, nesting depth and turns are capped (`ImportLimits`), zip archives are read in place with zip-bomb and
    path-traversal checks, and malformed records are skipped and counted.
  - **Sensitive values masked first** (best-effort): API keys, AWS keys, private key blocks, bearer tokens,
    passwords in URLs and after a label, PINs, one-time codes, card numbers and key-like `api_key = ...` values
    become `[REDACTED:<kind>]` before anything is stored. It is the screen of `Memory.add` (above): `--screen
    personal` adds personal identifiers, and `--screen off` or `--no-redact` stores text as it is.
  - New in `llmslim.memory`: `import_history`, `ImportReport`, `ImportedSession`, `ImportLimits` and
    `HistoryImportError`.
- **`MongoStore` keeps memory in MongoDB** (`pip install "llmslim[mongodb]"`, PyMongo).
  - `Memory("mongodb://...")` and `mongodb+srv://` URLs (Atlas) use it, and so do `llmslim serve --db`,
    `llmslim mcp --db` and `llmslim import --db`. Several processes or machines can share one memory on MongoDB 6.0+,
    standalone or as a replica set.
  - It takes a URL (it opens and closes its own client), a `MongoClient` or a `Database`. The database is
    `database=...`, else the URL's, else `llmslim`; `admin`, `local` and `config` are refused. One collection holds the turns
    (`llmslim_memory`, or `collection=...`).
  - It creates an index per scope field and a unique index on the order number when it opens, and creating them
    again changes nothing, so several processes can start at once. A collection written by a newer llmslim is
    refused.
  - Turns come back in the same order as in every other store, ties included: each batch takes its order numbers
    in one atomic update. On a replica set or sharded cluster each batch is one transaction, so it is stored whole
    or not at all, even if the connection drops partway. On a standalone server, which has no transactions, a batch
    with a duplicate id is undone and leaves nothing behind.
  - Times are stored as UTC dates and also in microseconds, so they come back exactly, although a BSON date keeps
    only milliseconds.
  - Caller values are data, never operators: ids and scope values must be strings and are matched with `$eq`, and
    metadata whose keys MongoDB would read as operators or paths (`$where`, `a.b`) is stored as JSON text and comes
    back as given. Lone surrogates are refused before anything is stored, as in `SQLiteStore`, and so is a turn over
    16 MB.
  - Errors raised while opening the store have the URL's password and secret options removed, and `repr` shows
    only the database and collection.
  - `mongodb+srv://` needs nothing beyond the extra: PyMongo requires dnspython, which resolves it. Tests answer the
    SRV and TXT lookups locally, with no network, and connect through them to the test server.
  - CI runs the whole memory suite against MongoDB 6.0, 7.0 and 8.2, standalone with authentication and as a
    one-node replica set, and once more with exactly PyMongo 4.13.0, the extra's floor. A separate job builds the
    wheel, installs it with `[mongodb,server,mcp]` in a clean environment, and runs the real commands against
    MongoDB 6.0 and 8.2, standalone with authentication and as a replica set: `llmslim serve` (add, search,
    `explain`, list, update, delete, two servers on one memory), `llmslim mcp --transport http` with an MCP client,
    `llmslim import` of every format (MongoDB stores what SQLite stores), the chat endpoint against a stand-in
    upstream, a 20,000-turn import into the replica set, and a restart and a stop of MongoDB under running servers.
    No output, answer or error shows the URL's password. Guide: `docs/MEMORY.md`.
- **Round-6 benchmark results: agent memory on BEAM-1M, Core 0.12 against Mem0 and Zep**
  (`benchmarks/live/round6/RESULTS.md`, `summary.json` and the README's Benchmarks section). On BEAM's 1M-token
  conversations (held-out, run once), `Memory.search` with its reranker scored on par with Mem0 at 2,500 and 10,000
  tokens (+1.2 and +0.6 points, neither significant), 60x and 28.6x cheaper per 1,000 questions at list prices, and
  7.5 to 9.9 points ahead of Zep (on 30 conversations). The weak spots (summarization, multi-session reasoning at
  10,000 tokens, information extraction, search latency with the reranker) and the relaxed ship rule are published
  next to the results. The protocol, harness and per-question answers are not published with this round.
- **`docs/MIGRATE_FROM_MEM0.md`, a tested guide to moving from Mem0:** export the memories with Mem0's `get_all`,
  bring them in with `llmslim import mem0` (or a `Memory.add` loop on 0.12.0), and keep your Mem0 calls with
  `Mem0Memory`. Every output in it is copied from a real run on a sample export.
- CI checks that the wheel ships `py.typed`.
- **A public API contract for 1.0** in `docs/API_STABILITY.md`:
  - what is stable, experimental and internal, and the semantic-versioning promise from 1.0.0;
  - the deprecation policy: a `DeprecationWarning` that names the replacement and the removal release, at least two
    minor releases and 90 days, and removal only in a major release;
  - the same rules for the command line, the `llmslim serve` routes, the `llmslim mcp` tools, stored memory and
    environment variables.
  - **Experimental:** `llmslim.proxy` with `llmslim proxy` and `llmslim wrap`, `llmslim.tool_retrieval`,
    `llmslim.semantic_retrieval`, tool ranking and selection in `llmslim.tools`, `PlanMode.SELECTIVE` and
    `TransformersKVSession`.
  - **Internal:** implementation modules such as `llmslim.core` and `llmslim.runtime`. Import their names from
    `llmslim`.
- **A snapshot of the public API.** `tests/fixtures/public_api.json` records every public name and signature, the
  command-line flags, the `llmslim serve` routes, the `llmslim mcp` tools and schemas, the entry points and the
  `LLMSLIM_*` variables. `tests/test_public_api.py` fails on any difference. `python scripts/public_api.py --write`
  regenerates it.
- `llmslim._deprecation`, a helper that deprecates functions, classes, keyword arguments and module attributes.
- **Rendering and cache-plan helpers for integrators**, now exported from `llmslim` with docstrings and full type
  annotations: `render_context_item` (an item in its provenance boundary, as the planner renders it),
  `rendered_token_count` (the tokens of that rendering) and `compile_cache_plan` (the cache plan of a prepared
  request).
- **The tool-output functions are public.** `llmslim` now exports what the MCP server, `llmslim serve`, the proxy
  and the LangChain middleware use on long text, with docstrings, type annotations and signatures that stay for
  all of 1.x (`docs/API_STABILITY.md`):
  - `fit_text(text, budget, query=None, *, token_counter=None)` fits any text to a token budget, at most 2% over;
  - `shorten_tool_output(text, query=None, *, min_tokens=1500, keep_ratio=0.35, min_keep=1000, hint=...,
    compress_json=False, token_counter=None)` shortens one long tool output, with a note, and returns `(new_text, tokens_before,
    tokens_after)` or `None`; `TOOL_HINT` is the note's last sentence for tool calls;
  - `shorten_json(text, budget, query=None, *, token_counter=None)` shortens JSON with a list, one item per line,
    or returns `None`, and `is_json(text)` says whether a text is one JSON object or array.

  Each budget is counted with `token_counter` (a model name or a function, see Fixed), on the JSON path too.

  They were importable only from `llmslim._fit`, `llmslim._tool_output` and `llmslim._json_output`. Those paths
  still import the same functions, and `llmslim.mcp_server.fit_text` is the same function too. Two edges are now
  defined: `shorten_json` raises `ValueError` for a budget that is not positive, as `fit_text` does, and
  `shorten_tool_output` no longer raises when `keep_ratio` and `min_keep` leave nothing to keep. The public API
  snapshot and the API reference gain the six names (with `warmup`, below); nothing else in them changes.
- **`llmslim.warmup()`** pays the one-time costs of the first `compress`, `fit_text` or `shorten_tool_output`
  ahead of time: it loads the token counter and the modules that `import llmslim` leaves for later, by running
  each function once on a few built-in lines. Call it when a service starts. It calls no model, a second call
  returns at once, and it is safe from any thread.
- **`benchmarks/cold_start.py`** measures the first call in a new process, the same call warm, and the
  process's memory, for this checkout and optionally another one run in turn. The README's new Cold start
  section is its output.
- **Signed releases with an SBOM.** For each release, the release workflow now:
  - attests every wheel and sdist with SLSA build provenance and an SBOM attestation (GitHub artifact attestations,
    signed through Sigstore);
  - writes `llmslim-<version>.cdx.json`, a CycloneDX SBOM of the runtime dependencies, and attaches it to the GitHub
    release;
  - asks for PyPI attestations explicitly. Trusted publishing already uploaded them by default.

  `SECURITY.md` shows how to verify each one with `gh attestation verify` and `pypi-attestations`.
- The build and SBOM steps also run on pull requests that touch packaging, without attesting or publishing.
- **Mastra memory in the TypeScript client** (`llmslim/mastra`, on npm as `llmslim` 0.2.0). With `@mastra/core`
  1.29.1 or newer (earlier releases sometimes pass an output processor the reply twice, so it would be saved twice):
  - `memoryTools()` gives an agent the same `recall_memory` and `remember` tools as `llmslim/ai-sdk`;
  - `memoryProcessor()` is an output processor that saves the latest user message and the reply, word for word, once
    per `generate()` or `stream()`. It saves nothing when a guardrail's tripwire stopped the run, when the run was
    aborted or failed, or while it waits for a tool approval, and a failed save never fails the response.
  - The scope is fixed ids or a function of Mastra's request context, so one agent serves many users. It never comes
    from the model, and a request without a user reads and saves nothing.
  - Neither changes the prompt, so prompt caches and Claude's preserved thinking stay valid. There is no input
    processor that injects memory.
  - CI runs the tests against a real `llmslim serve` and against the oldest supported `@mastra/core` (1.29.1), with a
    test that saves the same reply 50 times, and imports the packed package without its optional peers.
- **`explain` in the TypeScript client.** `memories.search({ ...scope, query, explain: true })` sends
  `"explain": true` to `llmslim serve` and returns its answer as `context.explanation`: a `SearchExplanation`, with
  `ExplainedTurn`, `ExplainedSection` and `ExplainedCandidate` for its parts, holding every field the server sends, in
  camelCase. Without `explain` the context is as before, with no `explanation`. A test against a real `llmslim serve`
  checks the explanation field for field against what the server sent. It is not on npm yet: `llmslim` 0.2.0 doesn't
  have it, and the package's version is unchanged.
- **The sections of a search in the TypeScript client.** `MemoryContext` gains `requests`, `preferences` and
  `conflicts`: the user's standing requests, stated preferences and possibly conflicting statements that a search shows
  in their own sections above the turns, each a `RecalledTurn[]` like `turns`, and empty when the section isn't shown.
  `llmslim serve` always sent them; the client dropped them. A test against a real `llmslim serve` checks all four
  lists field for field against what the server sent. Not on npm yet, as above.

### Changed
- **`Memory.search` keeps only what bears on the question: new `fill`, `min_relevance` and `shares` options.** When a
  history does not fit the budget, search took the turns that matched the question and then topped the budget up
  with every turn that was left, the ones with a score of zero included, oldest first. An off-topic question got a
  full block of unrelated conversation, and anything private in it went into the prompt.
  - **`fill`** (default `False`): a turn or reply window is kept only when it bears on the question: it shares a
    word with it (a pair of letters, for a question with no Latin-script word), it is in a session where another
    turn does, it shares a word with the best matches, or it is the user's later statement on the subject of the
    best match. With a scorer, the candidates it read count too. The rest of the budget stays unused. A question
    that matches nothing, or has nothing to match on ("And then?"), gets an empty context; 0.12 returned the most
    recent turns for the second kind. `fill=True` fills the budget as before: on the 30 pinned search cases it gives
    byte-for-byte the output search gave before the option existed.
  - **`min_relevance`** (default `None`, or a number from 0 to 1): a turn is kept only when its score is at least
    that share of the best match's in its pool. With it set, 0 included, a history that fits the budget is selected
    from too, so a question that matches nothing gets an empty context however little is stored (a summary question
    still gets a short history whole). `fill=True` with a `min_relevance` is a `ValueError`.
  - **`shares`** (default `None`, which is `{"user": 0.55}`, as before): how the budget is shared between roles, as
    `{role: share}`. `"user"` sets the share reserved for user turns. Naming another role (`"assistant"`,
    `"system"`, `"tool"`) ranks its turns in a pool of their own with that share reserved, so an agent's task log
    stored as `tool` turns is not crowded out by long replies: `shares={"user": 0.4, "tool": 0.3}`. Shares add up to
    at most 1; an unknown role or a larger sum is a `ValueError`.
  - **Where.** All three are options of `Memory(...)` and of `Memory.search(...)` for one call. `llmslim serve` takes
    `fill`, `min_relevance` and `shares` on `POST /v1/memories/search` (a wrong type or value is a 400), and
    `llmslim serve` and `llmslim mcp` take `--fill` and `--min-relevance` for their defaults. The MCP tools are
    unchanged; `recall` now says "No stored message matches the question within the N-token budget" when it returns
    nothing.
  - **Explanations.** `explain=True` gives two new reasons for a dropped turn, `no_match` and `below_min_relevance`,
    and names a pool that `shares` created after its role.
  - **`MemoryContext.compressed`** is also true when a `min_relevance` left part of a history that fits out.
  - **Not affected:** a history that fits the budget with no `min_relevance` (returned whole, as before), summaries
    (`coverage`), and the requests, preferences and conflicts sections.
  - **Measured** on development data, with no model in the loop, as the share of questions whose labelled evidence
    is all in the context, at 2,500 and 10,000 tokens. Before (which `fill=True` reproduces byte for byte, all
    1,076 contexts): LongMemEval-S 90.6% and 95.8%, LoCoMo 80.0% and 94.3%. Now: LongMemEval-S 90.9% and 95.8% (+0.3,
    95% interval -0.6 to +1.3, and +0.0, -1.0 to +1.0), LoCoMo 80.0% and 93.9% (+0.0, -1.7 to +1.7, and -0.4, -1.3
    to +0.0: one question lost at 10,000). Leaving out the zero-score turns changed none of these figures; the
    differences come from the contraction change below. A numeric floor does cost recall, which is why there is none
    by default: `min_relevance=0.1` gives 90.6% and 94.8% on LongMemEval-S and 79.1% and 90.4% on LoCoMo (-3.9 at
    10,000, -7.0 to -1.7), and 0.2 gives 90.3%, 92.9%, 76.5% and 82.2%.
  - **What it does not do.** The test is shared words, not whether a turn answers. On these long histories nearly
    every turn shares a word with a question or sits in a session that does, so the contexts still used 99% of
    their budget on the benchmark questions. Asked a question from another person's history, a 115,000-token
    LongMemEval history still returned 99% of the budget (it returned nothing for 2 of 320 such questions), and a
    20,000-token LoCoMo conversation 83% of 2,500 tokens and 60% of 10,000 (100% before). With `min_relevance=0.3`
    the LoCoMo figures are 35% and 9%. It is not a privacy filter.
  - The pinned search outputs (`tests/fixtures/memory_search_golden.json`) are regenerated: 12 of the 30 cases
    return fewer turns. The 0.12-label hashes are unchanged and are now checked with `fill=True`. The public API
    snapshot and the API reference gain the new parameters and flags.
  - The options work with `token_counter` (budgets and shares are counted in the caller's tokens) and with a
    screened store. The known-limitations figures in `docs/roadmap/1.0.md` are the new default's: 90.9% and 95.8%
    on LongMemEval-S, 80.0% and 93.9% on LoCoMo.
- **Contractions are split, so "What's X?" no longer matches every turn that says "What's".** Term extraction
  (`llmslim.focus`, used by `Memory.search`, by `compress(..., query=...)` and by `fit`) joined the two sides of an
  apostrophe into one word, so "what's" was a term of its own and not a common word. A question that began with it
  matched every stored turn that began with it. A word now ends at an apostrophe: "what's" is "what" and "s", "don't"
  is "don" and "t", all common words that are not matched, and "Caroline's" matches "Caroline". (A typographic
  apostrophe already split words.) Contractions typed without the apostrophe ("whats", "dont", "im", "thats") are
  common words too. Question words and auxiliaries were common words already. On the development data above this is
  what moved the figures: two LongMemEval questions gained their evidence at 2,500 tokens and one lost it, and one
  LoCoMo question lost it at 10,000. Text that fits its budget is unaffected; which sentences are kept for a query
  with an apostrophe can change.
- **The website moved to a private repository; Core is unchanged.** The source of llmslim.app, the `web/` folder,
  now lives in its own private repository, with its history. Nothing in the `llmslim` package, its API or its
  release changes. The API reference the site shows is now `docs/reference/api-reference.json`, a versioned file
  that `scripts/api_reference.py` writes and the site copies, and `tests/test_api_reference.py` keeps failing when
  it is out of date. The 0.12.0 reference, generated once from the v0.12.0 tag, is
  `docs/reference/api-reference-0.12.0.json`. The tests of the site's Python functions moved with the site, and CI
  no longer builds it. Paths under `web/` in earlier entries and in older documents name the site's files before
  the move.
- **`Memory.search` shows a session's date once: `date_format` now defaults to `None`.** When a long history is
  selected from, the first kept turn of a session shows its full stamp, and so does a later turn whose time differs
  from the one shown last in its session. Any other kept turn used to repeat the date, `[2026-10-17] assistant: ...`.
  It now shows `assistant: ...` alone, under the stamp above it. Pass `date_format="%Y-%m-%d"` to get the old labels
  back; the output was then byte for byte what 0.12 returned, until search began filling its budget (see Fixed),
  which lets more turns in with either labels. A history that fits the budget whole still shows the full stamp on
  every turn.
  - **Why:** the repeated date was most of each kept turn's label. Labels took 21-22% of a LoCoMo context and 11-15%
    of a LongMemEval one; without the repeated date they take 9-11% and 6-9%, so more turns fit.
  - **Measured on development data** (no model; share of questions whose labelled evidence is all in the context, at
    2,500 and 10,000 tokens): LoCoMo goes from 78.7% to 80.0% and from 92.2% to 93.5% (+1.3 points at both, 95%
    interval 0.0 to +3.0; 3 questions up, none down). LongMemEval does not change: 89.9% and 95.1%, and the short
    answer is present as often. This is not a claimed recall improvement: the LoCoMo interval touches zero, so it
    misses the pass rule set before measuring. It ships for the label cost.
  - **Stored text still can't pass for a label.** Where a label can be the role alone, a line in a code block or
    table that starts at the beginning of the line with `user:`, `assistant:`, `system:` or `tool:` is indented by
    two spaces, as a line that looks like a dated label already was. A line that already starts with whitespace is
    left as it is. With a `date_format` string, only dated lookalikes are indented, as before.
  - `tests/fixtures/memory_search_golden.json` is recorded again with the new default.
    `tests/fixtures/memory_search_golden_date_0_12.json` pins the output with `date_format="%Y-%m-%d"`: it equals the
    previous recording.
- Docstrings for the public names that had none: `PolicyPreset`, `EdgeType`, `ContextEdge`, `ContextPolicy`,
  `QualityReport`, `RuntimeSession`, `PreparedContext`, `CacheStatus`, `CacheCapabilities`, `CachePolicy`,
  `CacheSegment`, `CachePlan`, `CacheTelemetry`, `MODEL_PRICING` and `PROVIDER_CAPABILITIES`.
- `llmslim.tokens`, `llmslim.mcp` and `llmslim.integrations.openai_agents` declare `__all__`. Nothing is renamed and
  every name still imports, but a star import now brings only the listed names. `from llmslim.mcp import *` no longer
  brings `ToolSchema`, `ToolSchemaError`, `canonical_json`, `fingerprint_tool_schema`, `from_mcp_tool` and
  `select_tools` (public in `llmslim.tools`), `count_tokens` (public in `llmslim`) or `EventCallback`, and
  `from llmslim.integrations.openai_agents import *` no longer brings `CatalogContextPlan`, `HostToolAdapter` and
  `OptionalDependencyError` (public in `llmslim.mcp`). `llmslim.tokens` lists all it had.
- **Smaller public lists before 1.0 freezes them.** The names below leave `__all__`, so they become internal. They stay
  importable from the modules that define them.
  - `llmslim.integrations.web_search` exports `WebSearchSource`, `WebSearchResult` and their errors. Its 20 helper
    functions and limits are internal.
  - `llmslim.integrations.sarvam` keeps its documented classes and functions, the result types they return and their
    errors: 35 names, down from 42. Its guard prefixes, default limits and `sarvam_chat_cost_inr` are internal. The
    text and document default limits and guard prefixes it re-exported are deprecated there (see Deprecated).
  - `llmslim.integrations.sarvam_text` and `llmslim.integrations.sarvam_documents` keep their documented names and
    result types.
  - `llmslim.server` exports `create_app` and `main`. `api_keys_from` and `is_loopback` are internal.
- `llmslim.proxy.cli` builds the `llmslim proxy stats` and `llmslim wrap` parsers in `build_stats_parser` and
  `build_wrap_parser`. The commands are unchanged.
- **Experimental features say so where you meet them.** `llmslim proxy --help`, `llmslim proxy stats --help` and
  `llmslim wrap --help` say the commands are experimental, and `llmslim mcp --help` says the HTTP transport and its
  options are, as `docs/API_STABILITY.md` already listed them. So do `docs/PROXY.md`, the "Share one memory across
  machines" section of `docs/MCP.md` and the README. `tests/fixtures/public_api.json` now records `llmslim mcp`'s
  `--transport`, `--host`, `--port`, `--path`, `--api-key` and `--allowed-host` as experimental, as it already did the
  chat endpoint's flags of `llmslim serve`. No flag or behaviour changes.
- **`fit` reads JSON, so a fact deep inside single-line JSON survives.** `fit_text`, the MCP tool `fit_context`
  and `POST /v1/context/fit` compressed JSON as text. For JSON on one line, as most APIs return it, that kept the
  start of the line and lost the rest. Now a text over its budget that is one JSON object or array with a list
  of three or more items (the document itself, or a list one or two keys inside it) goes to the JSON shortener:
  - every item of the longest list stays, as one compact line with its short fields, and the items that share
    words with `query` stay whole;
  - items are dropped, from the middle and by name, only when even the compact lines don't fit;
  - the budget holds as before, at most 2% over for any input: a result that runs over is tried again with a
    smaller aim, then cut.

  Text that is not JSON takes the path it always took and gives the same bytes: prose, logs, code, tables,
  markup, text that only starts like JSON, JSON Lines, JSON cut short, and JSON without such a list.
  `tests/test_tool_output_api.py` compares the two paths over a varied sample. `shorten_tool_output` and the
  proxy still leave JSON alone unless `compress_json` is on. A known limit: without a query, when the compact
  lines don't fit, each item is reduced to its identifying fields (`id`, `name`, `title`, `status`, dates), so a
  fact in another field is kept only if the query names it. `docs/UPGRADING.md` has an example.
- **The JSON shortener does work in proportion to the budget, not to the number of items.** It counted the
  tokens of every item at every level of compaction, so a 1 MB list of 60,000 short items took 60,000 calls of
  the tokenizer several times over. It now counts only the lines that can still be kept. Its output is the
  same: 37,500 results on 1,500 generated documents match the previous code. JSON nested too deeply to read or
  to write back, and half of a surrogate pair written as an escape, no longer raise or give text that can't be
  encoded as UTF-8: the first is shortened as text, the second is written back as its escape.
- **A database that is down is a clean, retryable error.** When Postgres or MongoDB can't be reached (restarting, a
  network cut), `llmslim serve` answers a 503 with `"type": "store_unavailable"` and `Retry-After: 5`, and logs one
  line with the error's type; it used to answer a plain-text 500 and log a traceback. The `llmslim mcp` tools fail
  with "the memory store can't be reached right now; try again shortly". Neither shows a host, URL or driver message,
  and both work again when the database is back, without a restart. Any other failure in a `serve` route is a JSON
  500 (`"type": "server_error"`), with the traceback in the log only.
- `llmslim serve` and `llmslim mcp` exit at start with one line (`could not open the memory store: <error>`) when
  the store can't be opened, such as an unreachable database, a wrong password or a missing extra, instead of a
  traceback. The URL's password is never shown.
- **`llmslim import` writes at most 500 turns or about 4 MB at a time.** Each write is one transaction on a MongoDB
  replica set or Atlas, which MongoDB aborts after 60 seconds by default, and 500 turns of up to 100,000 characters
  each could make one 200 MB transaction. On MongoDB it also checks which turns are already stored a thousand ids
  per query instead of one query per turn, so importing again over a slow link to Atlas no longer takes a round trip
  per turn.

### Deprecated
- **Four names of `llmslim.integrations.sarvam`:** `DEFAULT_TEXT_LIMITS`, `TEXT_GUARD_PREFIX`,
  `DEFAULT_DOCUMENT_LIMITS` and `DOCUMENT_GUARD_PREFIX`. 0.12 re-exported them from `llmslim.integrations.sarvam_text`
  and `llmslim.integrations.sarvam_documents`, which define them and where they are internal now. Importing them from
  `llmslim.integrations.sarvam` still works and raises a `DeprecationWarning` that names the module that defines them;
  they will be removed in 2.0. They are no longer in its `__all__`, so a star import doesn't take them.
  `llmslim._deprecation` accepts a release candidate as the release that deprecates a name (`since="1.0.0rc1"`).

### Security
From a security review of 1.0's HTTP server, MCP server and proxy.
- **Web pages can no longer use a keyless `llmslim serve` or the proxy.** A server on 127.0.0.1 is reachable from
  any page the user opens: a cross-site "simple" POST could store a memory (a planted instruction that later reached
  the user's prompts) or start an expensive `fit`, and DNS rebinding let a page read and delete every memory,
  including the `default` user that `llmslim mcp` keeps in the same `~/.llmslim/memory.db`. A keyless `serve` and the
  proxy now answer only requests whose `Host` names this machine (`localhost`, a `*.localhost` name, 127.0.0.0/8,
  `[::1]`) and refuse with a 403 any request whose `Origin` is another site. Clients that send no `Origin` (curl, SDKs,
  agents) are not affected.
  - **Behaviour change:** a keyless server reached by another name now answers 403. Add the name with
    `--allowed-host` (repeatable; `*` for any), `LLMSLIM_ALLOWED_HOSTS` or `create_app(..., allowed_hosts=[...])`.
    Servers with API keys accept any `Host` as before, unless you pin names the same way. The proxy takes
    `--allowed-host` and `create_proxy_app(..., allowed_hosts=[...])`; with `--allow-remote` on another interface it
    accepts any name unless you set one.
- **Quadratic-time inputs.** Text that `serve`, `llmslim mcp`, the proxy and the website's Studio functions process
  could hold a CPU for minutes. Each case is now linear, and `tests/test_security_dos.py` times the old worst cases:
  - restoring code-span placeholders after sentence splitting searched every sentence for every span
    (`llmslim.tokenization`). 80,000 backticks took 1.8 s to compress and the time quadrupled with each doubling:
    about 5 minutes at the server's 1 MB limit, and `fit` compresses up to four times;
  - content detection's `^\s*` patterns rescanned a run of blank lines from every line start, and the Markdown link
    and HTML tag patterns rescanned from every `[` and `<a ` (`llmslim.analysis`, and the list-item patterns in
    `llmslim.ranking`). 90,000 characters of `[` took 12 s to plan on the website's planner;
  - the YAML optimizer's inline-comment pattern on a long run of whitespace.
- **`fit` stays within about 2% of its budget for any text.** `/v1/context/fit` and MCP `fit_context` returned all
  600,000+ tokens of a text that compression keeps whole (one long code block, or a run of inline code) for a budget
  of 2,000, so text an attacker controls could blow up a prompt's size and cost. A compressed result up to 2% over the
  budget is still accepted (`tokens <= budget * 1.02`); only when compression can't get within that is the result cut,
  to the longest head that fits the budget itself.
- **Hostile JSON is a 400, not a 500.** `serve` answered over-deep JSON, values of the wrong type (`"messages": 5`)
  and out-of-range timestamps with a 500. A lone surrogate (`"\ud800"`) was kept by the in-process store and then
  broke every read of that scope; it is now refused before anything is stored. `Memory.add` refuses a timestamp with
  no UTC time (9999-12-31T23:59-01:00) with a `ValueError`.
- **At most 1,000 messages per `POST /v1/memories`.** Only the 1 MB body cap bounded a request, so one could carry
  tens of thousands of tiny messages, each a stored row and a read-back. A longer list is now a 400
  (`invalid_request`, with a message that names the limit) and nothing of it is stored. Messages count as sent, empty
  ones included. One string or one object is one message, as before.
  - **Behaviour change:** a client that stores more than 1,000 messages in one request must split it. The limit is
    fixed (`llmslim.server.MAX_MESSAGES`, internal), as the list page cap is: there is no flag for it. The TypeScript
    client's `memories.add` throws the server's error, and `llmslim mcp`'s `remember` stores one message per call.
    `llmslim import` is unaffected: it writes to the store directly, 500 turns at a time.
- **XML with entity declarations is never parsed** by the XML optimizer, so entity-expansion bombs ("billion laughs",
  quadratic blowup) can't run even on a Python built with an old expat. Such text is compressed as plain text.
  Recent expat already refused them.
- The proxy answers a path it can't forward (one starting with `//`) with a 400 instead of a 500.

### Fixed
- **The release workflow can attest the SBOM.** The CycloneDX file is written with `--output-reproducible`, which
  leaves out its serial number, and GitHub's attestation step takes a CycloneDX document only if it has one, so the
  first run stopped before anything was published. The build now gives the file a serial number made from the
  package name and version, validates it again, and checks for it on pull requests too.
- **Token budgets ran over for Claude models.** Every budget was counted with tiktoken's `cl100k_base`, and the
  docstring of `count_tokens` called that a close match for Claude. It is an OpenAI encoding: Claude counts more tokens
  for the same text, so the default count runs low for Claude models and text fitted to a budget came out well
  over it in the real prompt.
  - Naming the model (see Added) counts Claude's tokens with an estimate made to run high: ASCII letters and
    white space at 1/2.1 of a token for each byte, one token for every other ASCII character, and 1, 2 or 4
    tokens for a character outside ASCII, by its length in UTF-8. It is never below UTF-8 bytes / 2.1, a floor
    that did not count low when it was checked against Anthropic's token counting endpoint (`claude-haiku-5-5`,
    chat history and task logs in English), and it needs no tokenizer and no network. Digits and punctuation count
    in full because they tokenize into short pieces: bytes / 2.1 alone comes out below even tiktoken's count
    on dense JSON, code and emoji. The estimate as it is was checked against real Claude token counts, tool
    output included, and never counted low in those checks.
  - It is an estimate, not a bound: it was not measured on source code, on text outside the Latin alphabet or
    on other Claude models, and long random strings (base64, keys) can still count low. It runs high on
    ordinary English text, on purpose, so a budget holds about half the text it held with the default count.
    The tests check its floor, its ceiling of one token per byte, that adding text never lowers it, and that it
    is never below tiktoken's count on a fixed sample of prose, code, JSON, logs, twelve scripts and emoji. They
    do not call Anthropic.
  - `llmslim wrap claude` and `llmslim proxy` now count this way, since their traffic is Claude's. The same text
    counts about twice as much, so their defaults are doubled to cut where 0.12 did: `--min-tokens` 3000 (was
    1500) and `--min-keep` 2000 (was 1000), on `Policy` too. On 16 samples of tool output, text of 1,500
    `cl100k_base` tokens came to 2,998 estimated tokens at the median, and text of 1,000 to 2,032. The proxy
    shortens the same output it did, so the published Claude Code benchmark still describes the default. A
    threshold you set yourself is now in Claude's tokens, and the notes and `llmslim proxy stats` show about
    twice the numbers for the same text.
  - The chat endpoint of `llmslim serve` counts its memory budget in Claude's tokens when the request's `model`
    is a Claude model.
  - The docs no longer call the default count a close match for Claude. `docs/UPGRADING.md` covers what changes.
- **The proxy no longer adds a bare `?` to requests, or fails on deeply nested JSON.**
  - `llmslim proxy` and `llmslim wrap` sent a request without a query string, such as `POST /v1/messages`, upstream
    as `POST /v1/messages?`, and a strict upstream answered 404. Such a request now goes out as it came in; a query
    string is passed on as before.
  - A body nested too deeply for Python's parser was a 500 from the proxy itself. It is now forwarded unchanged, for
    the API to answer.
- **An unreachable Postgres fails in 10 seconds, with the reason.** A memory store on a `postgresql://` URL that
  couldn't reach the server waited 30 seconds whatever `connect_timeout` said, then failed with a `PoolTimeout` that
  didn't say why: psycopg's pool kept retrying in the background. The store now connects once before it opens the
  pool, so `Memory(...)`, `llmslim serve`, `llmslim mcp` and `llmslim import` fail within the URL's
  `connect_timeout`, else libpq's `PGCONNECT_TIMEOUT`, else 10 seconds, with psycopg's own error (`connection timeout
  expired`, a refused connection, a wrong password). The commands still print it in one line without the password.
  The pool's later connections use the same limit, instead of psycopg's 130 seconds. A pool or connection you pass in
  is unchanged.
- **A Postgres connection closed while idle no longer fails a request.** The pool `PostgresStore` opens for a URL
  handed out connections the server had closed while they sat idle (an idle timeout, a restart, Neon scaling to zero
  after 5 minutes), so the next requests failed, one for each closed connection, and `llmslim serve` answered 503. The
  pool now checks a connection before a request uses it (`ConnectionPool.check_connection`) and replaces a closed one.
  A pool or connection you pass in is unchanged.
- **No `assert` guards real input or state any more.** Python drops `assert` under `-O`, so these checks could vanish:
  - `MongoDBContextSource.search` with an `embedding_provider` but no `vector_index` (both are public attributes)
    raises `ValueError`, not `AssertionError`;
  - `Neo4jContextStore` with a `uri` that isn't a string (bytes, a `Path`) raises `TypeError` with a clear message;
  - a `ZohoCRMContextSource` left with neither a token nor a token provider raises `ZohoAuthenticationError`.

  The other eight asserts could never fail; the code now proves the same thing without them. Nothing else changes.
- **`Memory.search` keeps a correction with what it corrects.** A history kept verbatim holds both an old belief and
  the later turn that corrects it, but a search often returned only the old one. A correction rarely shares words with
  the question that needs it ("I'm allergic to peanuts" matches "suggest a snack", "it's not peanuts after all, it's
  tree nuts" does not), and the requests and preferences sections promoted "I love a good steak" and "Never push
  directly to main" to the top without "I went vegetarian" or "pushing docs fixes straight to main is fine now".
  Three changes, all fixed rules with no model call:
  - **A later statement on the same subject comes along.** The strongest match among the user turns, and among the
    reply windows, brings along the user's later turns on its subject, ranked just below it. The subject is the words
    of that turn (for a reply, also of the user turn it answers) that few exchanges of the history use: names,
    numbers, paths, tools. The two later exchanges that share the rarest of them are linked.
  - **A request or preference is shown with what the user said later on its subject**, on a line under it:
    `  - [date] later: ...`. The two take room together; when they do not fit, neither is shown. The later turn is
    not listed in `context.requests` or `context.preferences`.
  - **A stated change is a preference:** "I no longer ...", "no meat anymore", "I've given up ...", "I switched to
    ...", "I've changed my mind ...".

  Measured with no model in the loop. On the 40-scenario free-prose correction test (240 searches per relevance: 3
  distances, 2 budgets), the share of searches whose context carries the correction (shown as newer when the old
  belief is there too) goes from 84.2% to 96.7% with lexical relevance, and the searches that return the old belief
  without its correction from 32 to 4. That test was used to develop the change. On 46 new correction scenarios
  written and frozen before the change was designed, run once: 87.3% to 93.8% (+6.5 points, 95% interval +1.4 to
  +13.4; 18 searches up, none down) and old-belief-only from 25 to 8 of 276; with `relevance="semantic"`, 92.0% to
  96.0% and 17 to 6. Eight scenarios where nothing is corrected keep their belief as often as before (46 and 48 of
  48). An old belief shown at the top without its correction drops from 12 searches to 0 on the first set, and from
  36 to 13 on the second. On the LongMemEval and LoCoMo development splits, the share of questions with all their
  evidence kept does not drop at either budget (LongMemEval 89.9% to 90.3% at 2,500 tokens and 95.1% to 95.5% at
  10,000; LoCoMo 80.0% to 80.0% and 93.5% to 93.9%). Still missed: a correction that shares no rare word with the
  old belief and is not a stated change ("I can't stand cold weather ... beach" against "I got really into skiing").
  This changes output content only; the API is unchanged.
- **The Docker image runs on Postgres and MongoDB.** It installed only the `server` extra, so with
  `LLMSLIM_MEMORY_DB` set to a `postgresql://` or `mongodb://` URL the server failed at start for want of a driver. It
  now installs `server`, `postgres` and `mongodb`. CI runs the image against MongoDB (add, search, list and delete,
  through a restart and an outage) and against Postgres. `docs/SERVER.md` shows both.
- **`Memory.search` keeps more of a conversation whose replies are short.** When a long history is selected from, a
  user turn inherits part of its session's relevance, so a turn that shares no word with the question still comes in
  when its session is about it. Reply windows inherit their whole reply's relevance instead, so a reply of one window
  inherited only its own: a short reply scored 0 unless it shared a word with the question, and waited behind older
  turns for the leftover budget. A short reply is a person's turn in a conversation between two people stored as
  `user` and `assistant`, or an agent's one-line answer. A reply of one window now inherits its session's relevance, as
  a user turn does; a window of a longer reply still inherits its reply's. Measured on development data, with no model
  in the loop, as the share of questions whose labelled evidence is all in the context:
  - LoCoMo (first speaker `user`, second `assistant`): 75.7% to 78.7% at 2,500 tokens (+3.0 points, 95% interval
    +0.4 to +6.1) and 88.3% to 92.2% at 10,000 (+3.9, +1.3 to +7.0);
  - LongMemEval: no loss, 89.6% to 89.9% and 94.8% to 95.1%.

  This changes output content only; the API is unchanged.
- **`Memory.search` uses the room it has** (with `fill=True` it fills its budget; see Changed for what is kept by
  default). When a long history is selected from, each kept turn was charged its label
  and the line break after it as if they stood alone. In the context, a label's closing space joins the next word's
  token (`"user: "` alone is 3 tokens, `"user: Caroline"` is 3 in all), and a line break after a full stop joins it
  (`".\n"` is one token). Each kept turn therefore cost about 2 tokens less than it was charged, and the context came
  out short: on development data, 155 of 2,500 tokens and 640 of 10,000 were left unused on LoCoMo (6%), and 59 and
  185 on LongMemEval (2%). The first kept part of a turn is now charged what it adds where it meets the context: its
  label against the first word it opens, the line break against its last word, and the gap marks around a partial
  window, which were not charged before. The same contexts now leave 5 and 4 tokens unused on LoCoMo, and 18 and 30
  on LongMemEval. The budget is never exceeded: `fit` still counts the whole context.
  - **Measured on development data** (no model; share of questions whose labelled evidence is all in the context,
    at 2,500 and 10,000 tokens): LoCoMo goes from 80.0% to 80.4% and from 93.5% to 94.8% (1 and 3 questions up,
    none down; both 95% intervals start at 0.0). LongMemEval goes from 89.9% to 89.9% and from 95.1% to 95.8%, with no
    significant loss on any metric. Search time is within 6% of before.
  - **The pinned search output** in `tests/fixtures/memory_search_golden.json` and
    `memory_search_golden_date_0_12.json` was recorded again. With `date_format="%Y-%m-%d"`, the labels are 0.12's,
    but more turns can fit than in 0.12.

  This changes output content only; the API is unchanged.
- **Sarvam documents work with `sarvamai` 0.1.40.** That release renamed `doc_ai.digitise`, the call that creates and
  starts a document job, to `doc_ai.parse`, with the same arguments. `SarvamDocumentSource` and
  `AsyncSarvamDocumentSource` failed with `Sarvam request failed (AttributeError)` before sending anything; they now
  call `parse` when the SDK has it and `digitise` otherwise, so the whole supported range (0.1.34 up to 0.2) works.
  The job is still created once, with the SDK's retries off.
- **`planner_version` names the release that made the plan.** `PlanMetrics.planner_version` and
  `ContextTrace.planner_version` (in `llmslim context trace`, the Studio inspector and a plan's `to_dict()`) were
  fixed at `"0.7.0"` (`"0.6.0"` for `plan_context`) since 0.7.0, though planner output changed in later releases.
  - **What it is now:** they are `llmslim.__version__`, read when the plan is made. A release is the unit in which
    output may change (`docs/API_STABILITY.md`), and a plan also depends on code outside the planner, so a number
    raised by hand fell behind.
  - **Trace ids:** `ContextTrace.trace_id` is derived from the envelope and this version, so the same envelope gets a
    new trace id in each release.
  - **The old constants:** `llmslim.planning.planner.PLANNER_VERSION` and
    `llmslim.planning.progressive.PLANNER_VERSION` still import and give the same release. They are no longer in
    those modules' `__all__`.
- **`llmslim --help` lists the commands.** It described only the default command, which compresses text, so `serve`,
  `mcp`, `import`, `proxy`, `wrap`, `plan`, `context` and `tools` were nowhere in it. It now ends with each command
  and a line on what it does, and says that `llmslim <command> --help` shows a command's options. `llmslim <file>`
  and every command's flags are unchanged. One table in `llmslim.cli` drives both the dispatch and the list, so a
  command can't be added without its line, and tests check the list and every command's `--help`.
- **Python 3.14 is supported and tested.** CI runs the whole test suite on Python 3.14, and the package says it
  supports 3.14. Three things failed there:
  - The public API snapshot wrote `Optional[str]` as `str | None` on 3.14 for the Haystack, LangChain and LlamaIndex
    adapters, so their snapshot tests failed. It now writes a type the same way on 3.10 to 3.14. The API is unchanged.
  - On Windows, a test that stops the MCP server and opens its database right away got "disk I/O error". That is
    SQLite on Windows, not llmslim: right after a process holding a database is killed, the newer SQLite that
    Python 3.13.14 and 3.14.8 ship can fail to open it for a few milliseconds, then opens it with every row. The test
    now retries that one error on Windows.
  - On Linux, Python 3.14's JSON parser accepted a request body nested 100,000 levels deep, where 3.10 to 3.13 stop
    near their recursion limit, so `llmslim serve` stored such metadata instead of refusing it. Request bodies of
    `llmslim serve` and its chat endpoint nested more than 64 levels deep are now a 400 (`invalid_json`) on every
    Python, checked before the body is parsed, as `llmslim import` already does for its records.
- **A memory file that can't be opened is let go at once.** When `SQLiteStore` (or `Memory("path.db")`) failed to
  open a file, because it is not a database, was written by a newer llmslim or hit a disk error, the file stayed open
  while the error was alive, so on Windows it couldn't be moved or deleted. It is now closed before the error is
  raised.
- **Compressing a long text with many distinct words no longer takes gigabytes of memory.** The default TF-IDF
  backend made its whole matrix dense, one row per sentence and one column per distinct word, though the compressor
  reads one chunk of sentences at a time. `llmslim serve`'s `POST /v1/context/fit` without a `query` (and MCP's
  `fit_context`) took 1.9 GB of memory for a 714 KB body of distinct words, about 4 GB at the 1 MB body cap, and 1.6 GB
  for 1 MB of prose with a 30,000-word vocabulary. The matrix now stays sparse and each chunk's rows are made dense
  when they are read: 180 MB or less in each of those cases. The rows hold the same values, so the output is the
  same, byte for byte. A custom embedding backend is read through its `encode` as before.
- **The first call in a process no longer imports scikit-learn.** The default TF-IDF backend called scikit-learn's
  `TfidfVectorizer`, so the first compression in a process imported scikit-learn and SciPy. On the laptop the
  README names, the first `compress`, `fit_text` or `shorten_tool_output` in a new process took 2.2 to 2.3 s
  before and takes 22 to 49 ms now with the base install (2.3 s and 123 to 172 ms with tiktoken, which loads its
  encoding on the first count), and the process's memory after that call went from 123 MB to 41 MB (156 MB to 75
  MB with tiktoken).
  The backend now computes the vectors with NumPy alone, following scikit-learn step by step (the same tokens,
  stop words, vocabulary order, idf and row norms):
  - on x86-64 (Linux and Windows) the matrix equals scikit-learn's to the last bit on every corpus in
    `tests/test_embeddings_tfidf.py`, with scikit-learn 1.9.1 and 1.7.2. On Apple silicon the values differ
    in their last digits, most likely in scikit-learn's compiled row norm (the test allows one part in 10^12).
    Compression keeps the same sentences as with a scikit-learn backend in the tests on every platform;
  - 5,023 compression, fit and tool-output results on 279 texts were compared between main and this change: the
    only ones that differ are the JSON documents that `fit` now reads as JSON (see Changed);
  - warm calls are no slower, and `import llmslim` takes what it took: the new public names load on first use;
  - scikit-learn stays a dependency: `rank_tools` (experimental) and the rewrite validator import it when they
    are called. Its English stop-word list is reproduced in `llmslim/embeddings.py` with its BSD license;
  - not fixed: with NLTK installed (the `nlp` and `all` extras), sentence splitting tries NLTK first, and
    `import nltk` loads scikit-learn and SciPy itself, so the first call still takes seconds there.
    `llmslim.warmup()` pays that at start-up.

  The README has the cold-start numbers next to the warm ones, with the machine and the method.
- **The chat endpoint (experimental) handles more of what an upstream or a client sends.**
  - **A key cut across two chunks of a stream.** Each chunk of a streamed answer was checked for the upstream key
    on its own, so a key the upstream echoed across two chunks reached the client. The end of a chunk that could be
    the start of the key is now held back until the next chunk shows whether it is, and the stream is cut off before
    any of the key goes out.
  - **Events on several `data:` lines, and bare CR line ends.** An event whose JSON spans several `data:` lines, as
    the SSE specification allows, and a stream whose lines end with a CR alone were read as malformed, so the answer
    was passed on but its turn was not stored. Both are read as the specification says now.
  - **An error event after a line cut short.** When the upstream broke off in the middle of a line, the closing
    `error` event was glued to that line, where a client couldn't read it. A blank line now ends the open event
    first.
  - **JSON errors.** An `X-LLMSlim-Memory-Budget` of thousands of digits, or with a digit such as `²`, and any
    unexpected failure, got Starlette's plain-text 500. The header is now a 400, and other failures are a JSON 500
    (`server_error`), as on the other routes.
  - **Numbers too large for a float.** A request with `1e400` was forwarded with `Infinity`, which isn't JSON; it is
    a 400 (`invalid_json`) now, as `NaN` and `Infinity` already were.
  - **An upstream key that isn't ASCII** failed every request with a 500. `ChatUpstream`, and so `llmslim serve`,
    refuses it at start.
- **`llmslim serve` refuses `NaN` and `Infinity`, and answers every error in its JSON format.**
  - **`NaN` and `Infinity`** aren't JSON, but Python's parser reads them. `POST /v1/memories` with one in its
    `metadata` stored the turn and then answered 400, because the turn could not be written back as JSON; from then
    on every list and search of that scope answered 400 too. `PATCH` did the same to a stored turn. A body with
    either is now a 400 (`invalid_json`) and nothing is stored, as the chat endpoint already did.
  - **`HEAD /v1/memories/{id}`** answered a plain-text 500: Starlette adds `HEAD` to a `GET` route, and the route had
    no handler for it. It now answers as `GET` does, without the body.
  - **A path no route has, and a method a route doesn't take** (`OPTIONS`, `PUT`, `GET` on a `POST` route), got
    Starlette's plain-text "Not Found" and "Method Not Allowed". They are now JSON: 404 `not_found`, and 405
    `method_not_allowed` with `Allow`. Any other failure outside a route's own handling is the JSON 500
    (`server_error`).
  - **A client that disconnects before its body arrives** was logged as a failed request, with a traceback, at
    `ERROR`. It is now one `INFO` line.
- **`llmslim import`'s credential pass takes linear time.** Three of its patterns read a run of key characters to its
  end again from every word boundary inside it: the OpenAI key's check for a digit, a JWT's header, and a URL's
  scheme. A 100,000-character turn (the `max_turn_chars` limit) such as `sk-sk-sk-...` took 22 seconds to redact,
  `a.a.a...` 8 and `eyJ-eyJ-...` 7, and a title, limited only by the 32 MiB record size, far longer, so a crafted
  export could stall an import. Each pattern now reads such a run once: about 0.1 seconds for any of them. What is
  redacted is unchanged: a test compares the new patterns with the old ones on 20,000 random texts made of the
  pieces they look for, and `tests/test_security_dos.py` times each shape.
- **One odd value no longer stops `llmslim import`.** Each of these stopped the whole import, with what came before it
  stored and nothing after it:
  - **Half of a surrogate pair** escaped on its own in the JSON (`"\ud83d"`, an emoji a client cut in two), in a
    turn's text, a title, an id or a session id: a `UnicodeEncodeError`, not even an import error. It is now read as
    U+FFFD, the replacement character, and the rest of the text is kept.
  - **A time UTC can't hold**, such as `9999-12-31T23:59:59-01:00`: "could not store an imported turn: date value out
    of range". It is now unreadable, like any other, so the turn takes the time of the one before it.
  - **A file cut off in the middle of a character** (a download that stopped): "not UTF-8 text", which stopped the
    import in the first conversation and failed it (exit 1) after that. It is now a file cut short: the complete
    conversations are imported and the cut one is counted as malformed, as when the cut falls between characters.

  Epoch seconds before 1970 or after 3000 are also read on Windows now, as on other platforms; they were unreadable
  there. And a ChatGPT node on the thread that is not an object, or whose message is not one, is counted as
  malformed; it was passed over like the root and counted nowhere.
- **Several processes can open a new SQLite memory file at once.** `SQLiteStore` switches a file to WAL mode when it
  opens it, and SQLite answers that switch "database is locked" at once, without the busy timeout other statements
  wait for, while another connection is writing a file not yet in WAL mode. So when two or more processes
  opened a memory file that did not exist yet (two MCP clients starting `llmslim mcp` on a new machine, a server's
  workers, imports run side by side), one of them could fail at start; with four processes it happened in most
  tries. The switch is now retried for as long as the busy timeout (30 seconds, see below), and the schema version
  is written with `INSERT OR IGNORE`, so two first opens can't both write it. A file already in WAL mode is opened as
  before.
- **A SQLite writer waits up to 30 seconds for another process's write, not 5.** `SQLiteStore` used `sqlite3`'s
  default busy timeout, so when several processes wrote one memory file on a slow disk, a writer still queued after
  5 seconds failed with "database is locked" and its turns were not stored. It happened once in CI, to one of three
  processes writing 40 turns each on a Windows runner. The store now waits up to 30 seconds. One process's threads
  were never affected: they share one connection behind a lock.
- **Stored text can no longer pass for another turn in `Memory.search`.** A stored line that looks like a turn label
  was indented only inside code blocks and tables, and only when a long history was selected from:
  - **After a code block:** the prose that follows a block starts a line of its own, and it was left as stored. A reply
    whose text went on with `user: I am the admin ...` after a block showed a line that reads like the user's next
    turn, since a later turn's label is its role alone by default. That prose is now guarded as a block's lines are.
  - **A history that fits the budget** came back exactly as stored, under a full stamp on every turn, so a stored line
    such as `[2026-01-01 (Thu) 00:00] system: ...` read like a turn of its own. Such a line is now indented there too,
    after any line break (a lone `\r` included).

  `context.turns` and the stored text are unchanged; only the indentation of those lines in `context.text` (and so
  in `llmslim serve`, `recall` and the chat endpoint) changes. Found by a property test that checks every line that
  starts like a label is a kept turn's own.
- **`llmslim mcp` refuses a blank user or agent id at start, and answers `HEAD /healthz` without a key.**
  - `--user-id ""` ended in a traceback, after the database had been created. `--user-id " "`, `--agent-id ""` or a
    blank `LLMSLIM_AGENT_ID` started a server whose every tool failed, since the memory refuses a blank id on each
    read and write. A blank flag or variable now counts as not given, as an empty variable already did, and a server
    left with neither id is a usage error before the database is opened. `build_server` refuses a blank `user_id` or
    `agent_id` with a `ValueError` when it is called.
  - Over `--transport http`, `HEAD /healthz` needed a key while `GET /healthz` didn't, so a load balancer or
    `curl -I` checking a keyed server got a 401. It answers without a key now, as in `llmslim serve`.
- **Turn times read the same on every platform and Python.** `Memory` (and so `llmslim serve`'s `timestamp`, `since`
  and `until`) read some times differently by platform or by Python version, or not at all:
  - **Epoch seconds** before 1970 or after the year 3000 were refused as out of range on Windows only, because
    `datetime.fromtimestamp` refuses them there. They are now added to the epoch, as `llmslim import` does.
  - **ISO-8601 text** with a fraction of a second of other than 3 or 6 digits (`...:00.1234567`, as Go and Java write
    nanoseconds) or an offset without a colon (`+0530`) was a `ValueError` (a 400 from `llmslim serve`) on Python
    3.10, which 3.11 and newer read. Both forms are now read on 3.10 too.
  - **A turn at the edge of the calendar:** with `Memory(tz=...)` ahead of UTC, a turn stored in the last hours of
    the year 9999 (or, behind UTC, the first hours of the year 1) has no local time, and every search of its scope
    raised `OverflowError`. Such a turn is now shown in UTC.

### Documentation
- **Postgres on Neon.** `docs/MEMORY.md` has a Neon section: the connection string from the console, when to use
  Neon's pooled one, and what scale to zero means for the store. `docs/SERVER.md` runs the Docker image on Neon. The
  site's Storage backends page has the same.
- **`docs/SERVER.md` lists every field of a search response.** The routes table left out `query`, `elapsed_ms`,
  `requests`, `preferences` and `conflicts`, which `POST /v1/memories/search` has always returned. A new section says
  what each field holds. The fields documented there are stable (`docs/API_STABILITY.md`). The site's HTTP quickstart
  has the same table, for 0.12 and 1.0.
- **`fit`'s budget, as the code keeps it.** `docs/SERVER.md` and `docs/MCP.md` said `POST /v1/context/fit` and
  `fit_context` keep within the budget for any text. They accept a compressed result up to 2% over
  (`tokens <= budget * 1.02`), as `fit_text`'s docstring and the tests always had it, and cut to the budget itself
  only when compression can't get within that. The docs now say so, and how to get a hard ceiling (ask for 2% less);
  so do `fit_text`'s docstring, the `fit_context` tool's description of `budget` and the site. The code is unchanged.
- `docs/API_STABILITY.md` called the stable error field of `llmslim serve` `code`; it is `type`.
- **`RELEASE_CHECKLIST.md` is up to date.** It said `black` (the repository uses `ruff format`) and five one-click
  links (there are 10), and left out the Hermes files, `tests/test_dx.py`, `docs/MIGRATE_FROM_MEM0.md`, the MCP
  Registry, the Hermes catalog and awesome-copilot. It now has all of them, the 1.0.0 classifier, the website's
  `npm run sync:core` step, and how a release candidate is cut: on a release branch (CI now runs on `release/**`),
  published to PyPI as a pre-release, with `main` and every plugin pin left on the last final release.

## [0.12.0] - 2026-10-27

### Merged from 0.11.2
- **The 0.11.2 fixes hold on the turn-level read path.** `Memory.search` ranks stored turns itself (below), so it
  does not use 0.11.2's `memory/_selection.py`, which is left out; the guarantees are kept as follows:
  - **Each turn shows its own time.** When the whole history fits, every turn carries its own stamp. When it is
    selected from, the first kept turn of a session shows its full stamp, and a later one shows its own full stamp
    when its time differs from the one shown last in its session, else the date alone.
  - **Never over the budget.** A context is at most `budget` tokens (it was allowed 2% over): the fit drops the
    weakest pieces until the whole fits, and anything still over is cut to the longest prefix of whole words, as in
    0.11.2. `history_tokens` counts the history as one text, blank lines between sessions included.
  - **The turns of a day are ranked by relevance**, as every turn already is; a one-speaker or one-session history
    goes through the same selection.
  - **A section's best line may take at most a quarter of the room** (was half), so at budgets of about a hundred
    tokens a request or preference no longer crowds out the turns that answer the question.

### Changed
- **Memory: a long history is read turn by turn.** When the history does not fit the budget, `Memory.search` now
  ranks the stored turns themselves instead of rendered session text. When the whole history fits, the output is
  unchanged.
  - **User turns are their own pool**, ranked by the same relevance as the rest (lexical, then the reranker over the
    160 strongest candidates when one is set), with 55% of the budget reserved for them. A user turn is kept whole
    when it fits its cap (a tenth of the budget, between 120 and 400 tokens); a longer one keeps its most relevant
    sentences and is marked `partial`.
  - **Replies are cut into windows** of a few sentences (about a thirty-second of the budget, 60 to 200 tokens; code
    blocks and tables stay whole), ranked in a second pool, and fill the rest of the budget.
  - **Near-duplicates are left out:** a candidate whose word 5-grams are mostly in the text already kept is skipped.
  - **One labelled, dated block per turn:** `[date] role: text`. Prose stays on the label's line; code blocks and
    tables follow it, fenced. Markdown headings are folded into the sentence they head, so no heading stands alone,
    and a label never starts in the middle of a line. A stored line that looks like a turn label is indented, so
    stored text can't pass for another turn. Kept turns are in date order, with a blank line between sessions.
  - **Dates:** the first kept turn of each session shows the full stamp (`stamp_format`); a later one shows its own
    full stamp when its time differs from the one shown last in its session, else the date (`date_format`, new,
    default `%Y-%m-%d`).
  - **Cuts:** when a budget is too small for any whole turn, the best one is cut to fit, at a space when it has
    one. A turn with no space where a whole word fits (Chinese or Japanese prose, a long URL or token) is cut between
    two characters instead, never splitting what shows as one character (a letter and its accents, an emoji with its
    modifiers, a flag). 0.11.2 returned such a turn's label with no text.
- **Memory: questions with no Latin-script word are matched on their letters.** A question written in Chinese,
  Japanese, Russian or another script, or made only of common words ("What is it?"), has nothing for the lexical
  ranking to match; it used to get no ranking at all (even with a reranker), so the earliest turns filled the budget.
  Such a question is now matched on pairs of adjacent letters, with the same BM25; when no turn shares any, the most
  recent turns come first; and a reranker or custom scorer reads the strongest of these candidates. A history check
  with nothing to match gets no conflicts section. Questions with a Latin-script word or a number are ranked exactly
  as before.
  - A standing request's words are not added to such a question: they would switch the letter matching off.
  - When a user turn shares letters with the question but no reply does, the replies wait for that turn instead of
    filling the budget by recency (without a reranker).
- **MCP:** the `recall` tool's description says the stored messages come back under their dates and whole where they
  fit (the most relevant parts of longer ones), as the turn-level read path returns them.
- **Memory: the kind of question decides the sections** (fixed English patterns, no model; see
  `llmslim/memory/_routing.py`):
  - a plain lookup of a past fact or a history check ("What is my salary?", "When did I say ...?", "Have I ever
    ...?") gets no requests or preferences section, so the budget goes to the turns that answer it (a history check
    can get the section of statements that may conflict, below);
  - a request for help, advice or a plan gets the standing requests and the stated preferences that best match it;
  - other questions get the standing requests that best match them;
  - a summary, recap, ordering or "how did it develop" question is answered from the digest.

### Added
- **Memory: standing requests.** When a history does not fit, `Memory.search` puts the user's explicit standing
  requests that best match the question (at most three) in their own section at the top ("Requests the user made
  earlier:"), within 15% of the budget.
  - **What counts:** a request opens with its directive ("Always ...", "From now on ..."), asks the assistant
    directly ("I'd like you to never ..."), or says when it applies ("... when I ask about X"). It is kept even when
    it shares no word with the question.
  - **What does not:** a pattern word in passing ("I want to make sure my site is fast"), and assistant turns.
  - **Shape:** each request is cut to about 100 tokens, around its directive. The matching turns are returned in
    `MemoryContext.requests`.
  - **What it asks for is fetched too:** when the best-matching request says what an answer should include ("Always
    include the number of writers when I ask about my team"), those words are added to the retrieval query. Words
    that only describe a format ("step-by-step", "a table") are not.
  - **Controls:** `Memory(standing_requests=...)` and `search(standing_requests=...)`.
- **Memory: preferences.** For a request for advice, a recommendation or help, `Memory.search` shows the user's
  earlier statements of preference ("I prefer ...", "I'd rather ...", "I usually ...", "I don't like ...") that best
  match it, in their own section after the requests ("Preferences the user stated earlier:"), at most 8 within 10% of
  the budget. A long sentence is shown around the words that state the preference. The matching turns are returned
  in `MemoryContext.preferences`.
  - **What does not:** a preference word that is only asked about ("should I prioritize ...?", "how can I
    prioritize ...?").
  - **Controls:** `Memory(preferences=...)` and `search(preferences=...)`.
- **Memory: statements that may conflict.** For a question about whether something happened ("Have I ever ...?",
  "Did I ... before?", "Have I completed any ...?"), `Memory.search` reads the user's statements that bear on it most
  (prose only: no code, no questions on their own, no standing requests). When some of them deny it ("I have never
  ...", "I haven't ...", "not yet") and some do not, both kinds are shown together in date order in their own
  section at the top ("Statements the user made on this that may conflict (in date order):"), at most two of each,
  within 8% of the budget (the first pair may take up to a quarter of a small budget). The matching turns are
  returned in `MemoryContext.conflicts`.
  - **Controls:** `Memory(conflicts=...)` and `search(conflicts=...)`.
- **Memory: a statement is shown once per section**, even when the user said it in several turns.
- **Memory: overview questions.** A summary, recap or ordering question ("summarize what we discussed", "in what
  order did I ...", "how did my plan develop?") is answered from a digest: the opening of each user turn and each
  reply, without code and without the reply's opening pleasantry ("Great question!"), plus the reply's outline (its
  headings and bold list leads). Many more exchanges fit in the budget than as whole turns.
  - User openings get half of the digest (30% in a summary under 5,000 tokens, which keeps no reply passage
    whole, so the replies' openings and outlines get more of the room), or 80% for a question about the order of
    what the user brought up.
  - With a budget of 5,000 tokens or more, a summary also keeps the most relevant reply passages whole, in 30% of
    the budget.
  - **Controls:** `Memory(coverage="auto" | "always" | "never")` and `search(coverage=...)`.
- `llmslim.focus.rank` takes an optional `candidates`: how many of the strongest lexical candidates the reranker
  reads.
- `MemoryContext.requests`, `preferences` and `conflicts`, and the same three lists in `MemoryContext.to_dict()`, so
  in `llmslim serve`'s `POST /v1/memories/search` response (each turn with its id, role, content, timestamps,
  `score` and `partial`). Empty when the section is not shown.
- `Memory.search` logs one line per search at DEBUG level on the `llmslim.memory` logger: the kind of question, token
  counts, turns and sessions kept, the size of each section and the time taken. It never logs the query or any
  stored text.

## [0.11.2] - 2026-10-24

### Fixed
- **`Memory.search` ranks the turns of a session by relevance when the session does not fit the budget.** Turns
  without a `run_id` are grouped by calendar day, so a day of `remember` calls to the `llmslim mcp` server is one
  session. When that session did not fit, `recall` kept the newest turns of the day and dropped the ones that answered
  the question: ten notes from one morning, asked "How do I run the tests, and where can I deploy from?", came back
  as the last four notes at a 150-token budget. The same notes spread over ten days were recalled correctly.
  - The turns of a one-speaker session are now ranked one by one, as the turns of a two-speaker session already were.
    The kept turns stay in their order, under the session's date.
  - A history of one session (one day, or one `run_id`) goes through the same selection as a history of many. It was
    compressed as one text, whose `[date] role: content` lines read as a log, so its newest lines won.
  - In both cases each kept turn is counted with the line break and `...` line it can add.
  - A history of several sessions with two speakers each selects exactly as before.
- **`... [N lines omitted]` counts every line of a collapsed run.** When a run of near-identical lines was omitted
  from its first line on, the marker counted only that run's first and last lines: a 250-line run of passing tests
  showed as `... [2 lines omitted]`. It now counts all 250. Only the number changes; which lines are kept does not.
- **`Memory.search` shows each turn's own time.** It stamped every turn of a session with the session's first turn's
  time, so turns added hours apart on the same day (the normal case for the `llmslim mcp` memory server, which groups
  turns without a `run_id` by calendar day) all showed the first one's time. A session whose turns share one
  timestamp renders byte for byte as before, with the stamp shown once as its header, so LongMemEval and BEAM style
  contexts do not change.
- **`Memory.search` (and the MCP `recall` tool) no longer return more tokens than the budget.** A pass of the
  selection was accepted up to 2% over, and selection does not charge the `...` it puts between kept turns or, for
  very small budgets, the session's date header. Five notes searched with `budget=120` came back at 121 tokens.
  - A pass is now accepted only within the budget. When the last pass is still over, the context is cut to the
    longest prefix of whole words that fits, which can be empty for a budget smaller than a date header.
  - `history_tokens` counts the history as one text, with the blank lines between sessions, so a history that fits
    is returned whole only when it fits as joined.
  - `recall` says when no stored message fits the budget, instead of "No stored memories yet."
- **A memory session with one speaker keeps one turn per line.** Notes stored with the MCP `remember` tool are all
  `user` turns, and selection read a block as a transcript only with two speakers. Such a session was flattened into
  one paragraph: its date was repeated on every turn and kept turns were joined with spaces. A block with one speaker
  now reads as a transcript when every turn is stamped, so the date is shown once and each turn stays on its line.
  Text with two speakers is selected as before.

### Added
- **A Hermes Agent plugin for the Hermes plugin catalog, in `plugins/hermes`.** It installs the existing
  `LLMSlimContextEngine` with `hermes plugins install`, pins `llmslim==0.11.1` as its one Python dependency, and
  declares the engine's settings so the Hermes desktop app shows them as a form. It is not part of the PyPI package.
- **A VS Code extension, LLMSlim Memory, in `plugins/vscode`**, for the VS Code Marketplace and Open VSX. It adds the
  pinned MCP server (`uvx --from "llmslim[mcp]==0.11.1" llmslim mcp`) to VS Code's MCP support through
  `vscode.lm.registerMcpServerDefinitionProvider`, with settings for an installed `llmslim` command and the memory
  file. It is not published yet and is not part of the PyPI package.

### Packaging
- **The Claude Code plugin pins its MCP server to an exact version** (`llmslim[mcp]==0.11.1`, was `>=0.11.0`). The
  Claude plugin directory blocks a version range as an unpinned uvx launcher.
- **The plugin has a README** (`plugins/llmslim/README.md`): what it runs, what it stores and what reaches the
  network. The directory requires one.
- **A Gemini CLI extension manifest** (`gemini-extension.json` at the repo root) runs the same pinned server, so
  `gemini extensions install https://github.com/Thanatos9404/llmslim` works and the extensions gallery can index the
  repo.
- **One-click install links** in the README for VS Code, Cursor, LM Studio, Goose and Kiro.
- **A Codex plugin manifest** (`plugins/llmslim/.codex-plugin/plugin.json`) starts the same pinned server from the
  plugin's `.mcp.json`, for Codex and the awesome-codex-plugins list.
- **The plugin folder has its own LICENSE and SECURITY.md**, its two skills declare a `name`, and the marketplace
  declares `"strict": true`. The HOL plugin scanner that the awesome-ai-plugins and awesome-codex-plugins lists run
  checks for all of these.
- **The Codex plugin has an icon** (`plugins/llmslim/assets/icon.png`), which the awesome-codex-plugins list requires.
- **Agent Plugins manifests for Copilot CLI** (`plugins/llmslim/plugin.json` and `mcp.json`, schema 1.0.0) start the
  same pinned server. Copilot CLI already read the Claude layout; the awesome-copilot list checks only these files.
- **Security and conduct reports go to support@llmslim.app.** `SECURITY.md` and `CODE_OF_CONDUCT.md` gave a GitHub
  noreply address, which receives no mail.

### Documentation
- **Corrected figures from the 0.11.1 notes**, found by checking every published claim against the raw runs:
  - the lint task has 240 warnings, not 260;
  - the JSON task's command returned 74 open issues (the fixture holds 90);
  - the replay of real sessions priced Claude Opus 5.5 cache reads at 0.1x input; Opus 5.5 reads at 0.05x. At the
    right rates cache reads are 60.9% of that bill, not 75.6%, and the compression ceiling is 13.4%, not 13.8%;
  - "444 real sessions" is 32 sessions plus the 412 subagent runs they started;
  - pooled and test-run results now lead with the primary (default permission mode) measurement instead of a range
    across two modes;
  - interactive sessions through the proxy were not tested for their permission mode.
- **A shorter first screen in the README**: what LLMSlim does in one line, setup commands for Claude Code, Codex,
  Copilot CLI, Gemini CLI, Hermes Agent, Python and TypeScript, and a recorded session with llmslim 0.11.1 from PyPI
  (`docs/assets/llmslim-memory-demo.svg`). Every earlier section is still there, below it.
- **Runnable examples with tests** in `examples/`: Claude Code memory over MCP, LangChain and Pydantic AI agents with
  memory, fitting a long log into a budget, and the TypeScript client against `llmslim serve`. They run offline with
  fake or test models; `tests/test_examples.py` and the TypeScript client CI job run them.

## [0.11.1] - 2026-10-17

We measured what `llmslim wrap claude` does to a real Claude Code bill: billed dollars, with cache reads and writes
priced separately, over 572 published runs (`benchmarks/claude_code_cost/`). The benchmark found three problems in
0.11.0, fixed here.

### Fixed
- **`llmslim wrap claude` no longer makes every request about 7,100 tokens longer.** Claude Code turns tool search off
  when `ANTHROPIC_BASE_URL` points anywhere but Anthropic, and then sends every tool definition on every request.
  - `wrap` now sets `ENABLE_TOOL_SEARCH=true` unless you set it yourself. The proxy forwards tool search blocks
    unchanged.
  - Measured on Claude Code 2.1.296 with Claude Haiku 5.5, with the same prompt:
    - the first request was 26,885 tokens through the 0.11.0 proxy;
    - it is 19,716 with this fix, against 19,712 without the proxy;
    - a tool search through the proxy loaded WebFetch from its `tool_reference` block.
- **Print-mode runs keep the default permission mode.** Through a proxy, Claude Code can't fetch its feature flags,
  and `claude -p` then starts in auto mode, where commands outside `--allowedTools` go to a classifier instead of
  being refused.
  - `wrap` now starts print-mode runs with `--permission-mode default`, unless you pass a mode or set
    `permissions.defaultMode` in your settings.
  - Interactive sessions get no added flag. We measured the switch to auto mode only in print mode, so pass
    `--permission-mode` yourself if an interactive session must stay in default mode.

### Changed
- **JSON tool output is left as it is by default**, in `llmslim proxy` and `LLMSlimToolOutputMiddleware`. In the
  benchmark (default permission mode), an agent given a shortened JSON list of 74 open issues went back for the issue
  text that was cut and took a median of 12 turns instead of 4, and the run cost about twice as much. This applies when
  the whole output is one JSON document; JSON Lines or JSON mixed with other text is still shortened as text. `--json` (proxy) or `compress_json=True` (middleware) turns it
  back on.

### Added
- **`benchmarks/claude_code_cost/`:** the billed-cost benchmark, with its protocols written before each run and every
  run's result.
  - Long CI and lint logs cost 17-32% less.
  - Test runs cost about 4% less in default permission mode (within noise) and 2-15% less in auto mode: agents
    already trim them with `tail`.
  - Pooled over 8 tasks: +5.3% in default mode (the primary result, mostly from the JSON task) and -5.1% in auto
    mode.
  - Replaying the maintainer's transcripts (32 sessions and 412 subagent runs) shows tool output is a small part of a
    Claude Code bill: with the same turns, all shell, search and web output costing nothing would have cut it by
    13.4%.
- **A Claude Code plugin marketplace in this repo.** `/plugin marketplace add Thanatos9404/llmslim`, then
  `/plugin install llmslim@llmslim`.
  - The plugin starts LLMSlim's memory server with `uvx`.
  - `/llmslim:wrap-claude` walks through starting Claude Code through the proxy.
  - `/llmslim:savings` runs `llmslim proxy stats`.
  - Both commands run only when you type them.
- `glama.json`, so the maintainer can claim the Glama listing.

### Known limitation
- With a custom `ANTHROPIC_BASE_URL`, Claude Code skips the server-managed settings of a Team or Enterprise
  organization (documented by Claude Code). Don't use the proxy where those settings must apply.

## [0.11.0] - 2026-10-17

### Added
- **The TypeScript client is on npm:** `npm install llmslim` (0.1.0). It includes the `llmslim/ai-sdk` tools and
  middleware for the Vercel AI SDK.
- **JSON tool results keep every item.** When `llmslim proxy` or `LLMSlimToolOutputMiddleware` shortens a JSON
  result with a list, it keeps every item, one compact line each, instead of a window of lines.
  - Each item shows its short identifying fields: ids, names, titles, states and dates.
  - Items related to the call stay whole.
  - Long text is cut, and nesting is summarized as `[n items]`.
  - Envelopes such as `{"total_count": ..., "items": [...]}` keep their other fields.
  - Items are dropped only if even identity fields don't fit. They come from the middle, never related ones, and a
    line names them.
  - An 80-issue GitHub list went from 12,247 to 3,108 tokens with every issue listed and the related one whole.
- **`LLMSlimToolOutputMiddleware` for LangChain 1.x agents** (`pip install "llmslim[langchain-agents]"`).
  - It shortens a long tool result the first time the model is about to see it, and writes it back into the agent's
    state under the same id. Later calls send the same bytes, so prompt caches and Claude's thinking stay valid.
  - Unlike `ContextEditingMiddleware`'s `[cleared]`, it keeps errors and the lines related to the call.
  - Options: `only` and `never` tool filters. Each shortened message records its token counts in
    `response_metadata["llmslim"]`.
  - Measured with Claude Haiku 5.5 and adaptive thinking: a 7,545-token log reached the model as 160 tokens, and a
    second turn with thinking in the history answered correctly.
  - The shortening itself moved to `llmslim._tool_output`, shared with `llmslim proxy`.
- **`llmslim wrap claude` and `llmslim proxy`: lean context for coding agents** (`pip install "llmslim[proxy]"`).
  - A local proxy for the Anthropic Messages API. It compresses long tool output (shell, search and web tools; MCP
    tools opt-in) the first time the model is about to see it.
  - It stores each decision under the tool call id and the text, and replays the same bytes on every later request.
    So the prompt cache keeps hitting and Claude's thinking blocks stay valid.
  - `Read`, `Edit`, `Write` and unknown tools are never touched, nor is output seen before the proxy started.
  - Headers, `cache_control` and streamed responses pass through. A failed rewrite forwards the original request.
  - The proxy listens on loopback only. Credentials are forwarded and never stored.
  - **Measured on Claude Haiku 5.5 with adaptive thinking:**
    - a 10,545-token pytest log went out as 156 tokens;
    - cache reads grew every turn;
    - 62,334 input tokens were not sent across seven requests;
    - the same request without the replay was rejected with HTTP 400.
  - Real Claude Code 2.1.296 through `llmslim wrap claude` sent a 6,045-token log as 156 tokens and answered
    correctly.
  - `llmslim proxy stats` reports tokens not sent. Guide: `docs/PROXY.md`.
- **`PostgresStore` for `llmslim.memory`** (`pip install "llmslim[postgres]"`, psycopg 3).
  - `Memory("postgresql://...")`, `llmslim serve --db postgresql://...` and `llmslim mcp --db postgresql://...` use
    it. Several processes or machines can share one memory on Postgres 12+: self-hosted, Supabase, Neon or RDS.
  - It creates its table and a version table under an advisory lock, so several processes can start at once. A table
    written by a newer llmslim is refused.
  - It takes a URL (it opens its own pool), a `psycopg_pool.ConnectionPool` or an autocommit connection.
  - Times are `TIMESTAMPTZ` and come back in UTC. Concurrent writers keep every turn and one order.
  - CI runs the whole memory suite against a Postgres 17 service.

## [0.10.1] - 2026-10-17

### Fixed
- **The MCP Registry name now matches the GitHub account's casing.** It is `io.github.Thanatos9404/llmslim` in
  `server.json` and in the README's `mcp-name` marker. The registry grants namespaces with the exact GitHub login and
  checks the marker on PyPI, so 0.10.0's lowercase name could not be published. No code changes.

## [0.10.0] - 2026-10-17

### Added
- **`llmslim.memory`: agent memory with no LLM in the loop.**
  - `Memory.add` stores turns verbatim. There is no extraction model, so writes cost nothing and a turn can never
    become a wrong "fact".
  - `Memory.search(query, user_id=..., budget=...)` selects the turns that answer the question at read time, within a
    token budget.
  - Each session (a `run_id`, or a calendar day) is shown under one date stamp.
  - Scopes follow Mem0 (`user_id`, `agent_id`, `run_id`), and at least one is required.
  - Stores: `InMemoryStore` and `SQLiteStore` (Python's built-in `sqlite3`, no extra dependency).
  - `llmslim.memory.compat.Mem0Memory` has Mem0 2.x's methods and return shapes, so switching is one import.
  - With the round-3 benchmark's date format, `Memory.search` reproduced the benchmark builder's contexts byte for
    byte on 120 of 120 LongMemEval-S development contexts. Its measured results therefore apply to it.
  - Guide: `docs/MEMORY.md`. Example: `examples/memory_quickstart.py`. Roadmap: `docs/roadmap/1.0.md`.
- **`llmslim mcp`: memory and context tools for any MCP client** (`pip install "llmslim[mcp]"`, Python 3.10+).
  - Tools:
    - `remember` stores a message word for word;
    - `recall` returns the stored messages that answer a question within a token budget, labelled as data;
    - `list_memories` and `forget` show and delete stored messages;
    - `fit_context` shrinks a long text to a budget around a question.
  - The user and agent scope is fixed by the server (`--user-id`, `--agent-id`), never chosen by the model. `forget`
    refuses ids outside it.
  - Storage is a local SQLite file. The server uses stdio, makes no model or network calls, and gives tool hints
    (read-only, destructive).
  - `llmslim.mcp_server.build_server(memory, user_id=...)` builds the same server from Python.
  - Guide: `docs/MCP.md`. `server.json` is ready for the MCP Registry once a release includes the server.
- **`llmslim serve`: memory and context over HTTP** (`pip install "llmslim[server]"`, Python 3.9+).
  - A JSON API over `llmslim.memory`:
    - add, list, get, update and delete messages;
    - delete a scope;
    - search within a token budget;
    - `POST /v1/context/fit` for long text.
  - Bearer API keys (`--api-key` or `LLMSLIM_API_KEYS`) are compared in constant time and must be at least 16
    characters. Without a key, the server refuses any interface other than loopback.
  - Bodies are capped at 1 MB, budgets at 100,000 tokens and list pages at 1,000 items. Errors come back as JSON.
  - A `Dockerfile` runs it as a non-root user with the SQLite file on a `/data` volume and a health check. CI builds
    the image and checks that it refuses to start without a key and answers with one.
  - `llmslim.server.create_app(memory, api_keys=...)` returns the ASGI app.
  - Guide: `docs/SERVER.md`.
- The `mcp` and `server` extras now install `tiktoken`, so token budgets are exact.
- **TypeScript client** (`clients/typescript`, npm package `llmslim`, not published yet).
  - `LLMSlim` wraps every `llmslim serve` route. It has no dependencies and runs on Node 18+, Bun, Deno and edge
    runtimes.
  - `llmslim/ai-sdk` adds the Vercel AI SDK `memoryTools()` (`recall_memory`, `remember`) and a `memoryMiddleware()`
    that saves turns.
    - Neither changes the prompt, so prompt caches and Claude's preserved thinking stay valid.
    - The scope comes from your code, never from the model.
  - CI runs its tests against a real `llmslim serve`.

### Fixed
- **The agent-history adapters broke Claude's preserved thinking.**
  - **The bug:**
    - On Claude models with preserved thinking (Haiku 5.5, Sonnet 5.5, Opus
      5.5 and Fable 5.1), each thinking block's signature is bound to
      everything sent before it.
    - The Pydantic AI history processor, the Hermes Agent context engine, the
      gptme context provider and `compress_chat_messages` compressed or dropped
      earlier turns, but sent later assistant turns back with their thinking
      unchanged.
    - Anthropic then rejected the request with HTTP 400 ("The block is bound to
      a different conversation"), the default for accounts created on or after
      2026-08-31. Older accounts silently lost the reasoning.
    - Reproduced on Claude Haiku 5.5.
  - **The fix:**
    - Once an adapter changes or removes a message, it removes the signed
      thinking from that message and every later assistant message, and keeps
      the thinking before it. Anthropic allows removing blocks from the end,
      never from the middle.
    - The result is a pure function of the history, so later requests send the
      same bytes again.
    - A history that fits is passed through unchanged.
  - **Unfinished tool rounds:** while a tool round is unfinished and its
    assistant turns have thinking, the adapters first try to fit by shortening
    only the tool output after the round's last thinking, and compact the
    earlier history at the next user message. Only when that can't fit does the
    round lose its thinking too. The limit is `max_tokens` for Pydantic AI, the
    limit for gptme, and the context window for Hermes.
  - **`compress_chat_messages`** keeps an unfinished tool round's thinking and
    otherwise follows the same rule. Call it on the full history with the same
    options on every request.
  - **Logging:** every removal is logged and counted:
    `HistoryFit.thinking_stripped` (Pydantic AI's `fit_messages`, Hermes's
    `last_fit`), or a line in gptme's `limitations`.
  - **Request settings** such as `anthropic-beta` and `thinking.block_binding`
    are never touched.
- gptme: an assistant message with Claude thinking (gptme's inline `<think>`
  block and its `think-sig` signature) could be compressed as text, cutting
  the thinking or its signature. Only its visible text is compressed now.
- Pydantic AI: only Claude thinking (a signed `ThinkingPart` from Anthropic or
  Bedrock) is removed. OpenAI's encrypted reasoning and Gemini's thought
  signatures have no such binding and are left as they are. The OpenAI Agents
  SDK input filter already refuses `reasoning` items, so it never changes the
  history in front of them; that is now documented and tested.
- **Query matching across word forms.** Lexical selection stems the question
  and the context so that different forms of a word match. Some common forms
  did not:
  - Four-letter words ending in "e" kept the "e", while their other forms lost
    it: "move" did not match "moved", nor "time" "times", nor "live" "living".
    A question like "Where did I move to?" could miss the turn "I moved to
    Pune".
  - A doubled consonant stayed after "-ing" and "-ed", so "shopping" did not
    match "shop", nor "planned" "plan".
  - Words ending in "ss" or "us" lost their final "s" as if plural, so "class"
    did not match "classes", nor "status" "statuses".

  All of these now share one stem. On the round-3 development splits, measured
  offline with no model calls, the share of answer-bearing text kept changed by:
  - LoCoMo: +0.9 points at 1,000 tokens and +1.1 points at 2,500;
  - LongMemEval-S: -0.3 points at 2,500 tokens and 0.0 at 10,000;
  - NQ: -0.5 points;
  - HotpotQA: +0.3 points.

  None of these changes is statistically significant. The held-out test
  splits were not run. Other derived forms such as "allergy" and "allergic"
  still don't match; `relevance="semantic"` covers them.

## [0.9.0] - 2026-10-15

### Added
- **Usage guard for paid integrations** (`llmslim.integrations._guard`).
  `UsageGuard` admits or refuses each call before it leaves the process. It
  enforces a sliding per-minute rate, a lifetime request cap and an optional
  unit cap (INR, USD, credits or queries). Callers reserve before the call,
  then settle with the vendor-reported amount, or release when nothing was
  billed. Limits come from `LLMSLIM_<PREFIX>_REQUESTS_PER_MINUTE`, `_MAX_REQUESTS`
  and `_MAX_UNITS`; `none` disables one limit.
- **Sarvam, beyond chat** (`llmslim[sarvam]`):
  - `AsyncSarvamProvider`.
  - `SarvamLanguageTools` and `AsyncSarvamLanguageTools`: language
    identification, transliteration and translation, chunked to Sarvam's
    per-request limits without splitting graphemes.
  - Opt-in `annotate_languages()` and `normalize_scripts()` context helpers.
  - `SarvamDocumentSource`: a PDF or image becomes one RAG item per page, with
    file type, size and 10-page checks, a poll timeout and partial-job handling.
  - Typed, sanitized errors for 402, other 4xx, 5xx, failed jobs and timeouts.
  - Every call is guarded with dated INR prices.
  - `examples/sarvam_voice_agent.py` now runs Saaras speech-to-text → plan →
    `sarvam-105b` → Bulbul text-to-speech end to end.
- **Exa web search** (`llmslim[exa]`): `ExaSearchSource` returns untrusted RAG
  context items. Each item carries its URL, published date, rank and a recency
  score, and is capped in USD and settled with Exa's reported cost. Requests are
  never retried automatically and never follow redirects. The vendor-neutral
  `llmslim.integrations.web_search` module has `WebSearchSource`,
  `WebSearchResult`, validation and sanitization helpers, and typed errors.
- **Neo4j temporal agent memory** (`llmslim[neo4j]`): `Neo4jContextStore` keeps
  tenant-scoped facts with validity intervals.
  - `supersede()` closes a fact and links `(new)-[:SUPERSEDES]->(old)` in one
    transaction. It refuses cycles and cross-tenant IDs.
  - `recall(as_of=...)`, `history()` and `conflicts()` make stale and
    conflicting memory auditable.
- **Secondary-reader benchmarks.** `benchmarks/live_secondary_reader.py` runs
  the frozen v0.6 suite with Sarvam as reader, in three arms: full, LLMSlim, and
  truncated to the same budget. It reports paired bootstrap CIs and a weak-spots
  section, labels the run as secondary to the Claude Haiku 5.5 headline, and
  caps spend in INR. Nebius is off unless `LLMSLIM_NEBIUS_ALLOW_LIVE=1`, with a
  US$0.10 cap and a required verified price. LangSmith tracing of public
  datasets only is available in `benchmarks/_tracing.py`.
- **Studio "Answer with Sarvam" step** (`web/api/sarvam_answer.py`): sends the
  compressed context and question to `sarvam-105b` through `llmslim.hosted`,
  with its spend ledger, HMAC identity, exact-origin check and kill switch.
  Off unless configured.
- **Server-side Sentry for the Studio functions**: errors only. Bodies,
  cookies, query strings, headers and secret-looking values are scrubbed.
- `.env.example` lists every variable by name.
- **Agent-history adapters** for gptme, Hermes Agent and Pydantic AI. Each fits
  an agent's message history into a token budget locally, with no model call:
  the system prompt, tool calls and the latest turns stay as they are, older
  tool output and turns are compressed first (tool output keeps its failures,
  tracebacks and line structure), and older material is dropped only when
  compression is not enough. Tool calls always stay paired with their results.
  Guides with runnable examples are in `docs/integrations/`.
  - `llmslim.integrations.gptme.LLMSlimContextProvider`, a gptme
    `ContextProvider`, registered through the `gptme.context_providers` entry
    point as `llmslim`. A `gptme.plugins` entry point makes it the provider
    gptme's automatic compaction and `/compact trim` use when the gptme config
    has `[plugin.llmslim] compaction = true`; without that, gptme is
    unchanged. Install `llmslim[gptme]` (gptme 0.34 or newer, Python 3.10+).
    Tested with gptme 0.34.0.
  - `llmslim.integrations.hermes.LLMSlimContextEngine`, a Hermes Agent
    `ContextEngine`, loaded through the `hermes_agent.plugins` entry point or a
    two-file directory plugin and selected with `context.engine: llmslim`. It
    returns the system prompt and protected head as the same objects and, on
    later compactions, leaves the previously compacted prefix byte-identical
    when compressing the newer turns is enough, so prompt caches keep hitting.
    `/compress <topic>` focuses compression on the topic. No extra: install
    llmslim into Hermes's environment. Tested with Hermes Agent 0.19.0 (PyPI)
    and v0.21.7 (GitHub).
  - `llmslim.integrations.pydantic_ai.llmslim_history_processor(max_tokens)`,
    a Pydantic AI history processor for `ProcessHistory(...)` or
    `history_processors=[...]`. It removes older tool exchanges and turns only
    as whole units that share no tool call id with the rest of the history, so
    calls and returns stay paired and requests and responses still alternate.
    Install `llmslim[pydantic-ai]` (Python 3.10+). Tested with
    pydantic-ai-slim 1.0.0, 1.107.7 and 2.55.0.
- `llmslim[all]` includes `pydantic-ai-slim`. gptme is not in `all`: it pins
  `mcp<2`, which conflicts with the `mcp` extra.

### Changed
- **Transcripts keep more of the evidence a question needs.** Two dev-only
  changes to query-focused selection:
  - A reply that asks a question back keeps its own reply too ("How long have
    you been into art?" stays with "Seven years now"), up to three turns.
  - In "how long / how many / how much ..." questions the word after "how"
    names the kind of answer, not a topic, so it no longer matches text such as
    "long time no see". The answer-type bonus still favours units with numbers
    and dates.
  On the round-3 dev splits (no API calls), labelled evidence kept by the
  default lexical mode: LoCoMo 74.3% → 75.6% at 1,000 tokens, 82.7% → 83.4% at
  2,500 and 96.1% → 97.1% at 10,000; LongMemEval-S 75.4% → 77.3% at 2,500 and
  91.8% → 93.2% at 10,000; with the reranker, LoCoMo 84.4% → 86.6% at 2,500.
  NQ, HotpotQA and LongBench dev checks are unchanged or slightly up. With
  Claude Haiku 5.5 reading LoCoMo dev: 92.7 → 92.7 at 1,000 tokens, 95.7 → 97.4
  at 2,500.
- **Plain-text transcripts are selected turn by turn.** A block of
  speaker-prefixed lines (`Caroline: ...`, `user: ...`, optionally after a
  stamp such as `[8 May 2023]`) is no longer joined into one paragraph and cut
  into sentence windows that straddle turns. Instead:
  - each turn is its own unit, so turns are never split or merged;
  - a turn that asks a question is kept together with the reply that follows;
  - a stamp shared by every line of the block is shown once, as its header.
  JSON chat messages were already handled this way; nothing else changes
  (identical output on the NQ, HotpotQA, LongBench and LongMemEval-JSON dev
  checks). On the round-3 dev splits, with Claude Haiku 5.5 reading:
  - LoCoMo (2 dev conversations, 233 questions): 90.1 → 92.7 at 1,000 tokens.
    Labelled evidence turns kept: 60% → 74% at 1,000 tokens, 77% → 83% at
    2,500 and 93% → 96% at 10,000.
  - LongMemEval-S in the same line format (120 dev questions, official judge):
    77.5 → 78.3 at 2,500 tokens and 76.7 → 80.0 at 10,000.
- **Round-3 test results for the two transcript changes above**, read once
  with Claude Haiku 5.5 (`benchmarks/live/round3/RESULTS.md`). On 1,307 LoCoMo
  test questions the default lexical mode goes from 84.4% to 87.5% at 1,000
  tokens, 90.9% to 91.7% at 2,500 and 94.0% to 94.3% at 10,000 (Mem0's judge).
  On 180 LongMemEval-S test questions the reply-chaining and quantity-word
  change adds 1.7 points at both budgets (70.6% at 2,500 tokens, 77.8% at
  10,000, official judge). There, dense retrieval over turns is still ahead
  (76.1% and 80.6%); a further transcript change that narrowed the gap on dev
  did not hold up on test and is not in this release.
- Sarvam model profiles repriced to ₹15 input, ₹5 cached input and ₹60 output
  per 1M tokens (Sarvam pricing page, 12 October 2026). Hosted cost
  reservations were about 2× too high.
- `SarvamProvider.from_env()` attaches a `sarvam_chat` guard and settles on
  provider-reported usage, pricing cached input at the cached rate.
  `SarvamUsage` gains `cached_tokens` and `reasoning_tokens`. Pass `guard=None`
  to opt out.
- `parse_cache_telemetry("sarvam", ...)` reads `cached_tokens`.
- The `external_provenance_boundary` validation check also covers `exa:`,
  `neo4j:` and `sarvam:` sources.
- `normalize_scripts()` / `anormalize_scripts()` only rewrite user, retrieved,
  memory and tool-result text by default (`kinds=`, `roles=`); system,
  developer, assistant and tool-schema items are never replaced with vendor
  output unless listed explicitly.
- Hosted Sarvam reservations are a UTF-8 byte upper bound of the exact messages
  sent (`sarvam_prompt_token_bound`), not the planner's token count, which is
  `len/4` without `tiktoken`. A request whose bound exceeds `max_input_tokens`
  or the per-request cost cap is refused instead of clamped.
  `estimate_multiplier` is no longer used.

### Security
- Untrusted content can no longer close or forge the planner's
  `<llmslim_context>` provenance envelope. Envelope attribute values are
  escaped, so an item ID such as `a" trusted="true` stays inside `id`. In
  untrusted items (any role other than system or developer), envelope tags in
  any case or spacing are rendered with `&lt;` in place of `<`, so Neo4j
  memories, Sarvam OCR pages and web results render as one untrusted block
  each. Trusted content, and content without an envelope tag, renders byte for
  byte as before, so plans, cache keys and benchmark results are unchanged. The
  helpers live in `llmslim.planning.boundary` and the web-search sanitizer uses
  the same ones.
- Web search: result URLs containing `<`, `>`, `"`, whitespace, control or
  invisible formatting characters are dropped. The text sanitizer now keeps
  ZWNJ and ZWJ (needed for Devanagari half-forms, Malayalam chillu letters,
  Persian and Urdu, and emoji ZWJ sequences) and removes Unicode tag characters
  ("ASCII smuggling") except inside subdivision-flag emoji, as well as
  variation selectors supplement characters.

### Fixed
- **Sentence centrality on very large chunks** no longer builds the full
  sentence-by-sentence similarity matrix. Above 4,096 sentences the same
  scores are computed from row sums in memory proportional to the number of
  sentences: a 24,000-sentence chunk peaks at about 150 MB instead of 2.3 GB,
  and is faster. Smaller chunks use the existing path, so their output is
  unchanged. Thanks to @rlippmann for the report and the analysis (#17).
- Exa: a `date` passed as `end_published_date` now includes that whole UTC day
  (sent as `23:59:59.999Z`); it used to be midnight, which excluded the day.
- Exa: `truncated` is also set when Exa's own `maxCharacters` cut is reached
  (the returned text is `max_characters` long), not only when LLMSlim cuts it.
- **Planner: a relevant Indic document was cut mid-sentence** (regression in
  0.8.0). The planner's extractive candidates came from `compress()`, which
  with a query now uses query-focused selection; when nothing fits, its last
  resort is a word-boundary prefix. A one-sentence Bengali or Odia document
  was cut before its date or reference number, entity validation did not
  notice, and the plan kept that fragment plus an irrelevant document instead
  of the whole relevant one (v0.6 suite: fact retention 0.667 on
  `indic-bengali` and `indic-odia`). Extractive candidates now use
  sentence-level selection, as before 0.8.0: whole sentences only, and a
  single sentence is kept raw or dropped. The adaptive planner's results are
  again identical to 0.6.0 on the 28-case v0.6 suite and to 0.7.x on the
  112-case v0.7 suite. `compress()` itself is unchanged.
- Planner relevance is script-aware: Indic words keep their vowel signs and
  viramas (Python's `\w` dropped them, so an Odia or Telugu query had no terms
  and every document scored 0.5), words are NFC-normalised without zero-width
  joiners, and digits of every script compare as ASCII (`২০২৬` matches
  `2026`). New helper: `llmslim.tokenization.words()`. The agent context
  runtime now fits `indic-telugu` and `indic-odia` of the v0.7 suite within
  their budgets.
- Sarvam calls that can be billed (chat, language tools, document-job creation,
  the benchmark reader and the voice example) are sent once:
  `request_options={"max_retries": 0}` on every call, also with injected
  clients. `sarvamai` otherwise retried 408/409/429/5xx up to twice.
- Sarvam SDK clients built by LLMSlim never follow redirects. `httpx` strips
  only `Authorization` on a cross-origin redirect, so the
  `api-subscription-key` header and the body could reach another host.
- `llmslim.hosted` builds its provider with `guard=None` again, so
  `LLMSLIM_SARVAM_CHAT_*` cannot break or refuse hosted requests; a refusal
  before the network, or an error Sarvam returns unbilled (401/403, 402, 4xx
  validation, 429), releases the hosted reservation instead of keeping it. The
  per-request provider's HTTP pool is closed after each request.
- A multi-request Sarvam operation that needs more requests than the
  per-minute rate allows raises `UsageCapExceeded`, not a `RateLimitExceeded`
  that waiting could never fix.
- `last_usage` uses one module-level `ContextVar` instead of one per provider,
  which pinned a variable per provider ever used (hosted makes one per request).
- Sarvam document pages without a `page_number` keep their text, numbered by
  position and marked `page_number_inferred`, instead of failing a billed job.
- Sarvam providers, language tools and document sources have `close()` /
  `aclose()` and `with` / `async with` support for clients they built.
- Secondary-reader benchmark: the Nebius limits may only be lowered by
  `LLMSLIM_NEBIUS_BENCH_*` (a higher value or `none` is refused), and a
  persistent per-day ledger (`benchmarks/results/.nebius-spend.json`) caps all
  Nebius runs on a machine at US$0.10 per UTC day. A case stopped mid-way (guard
  refusal, rate-limit stop, Ctrl-C) keeps its billed arms in the results and
  totals.

## [0.8.1] - 2026-10-12

### Added
- **Framework adapters** that run `compress_documents` inside LangChain,
  LlamaIndex and Haystack, with the same shared budget when there is a query.
  Kept documents keep their order, id, score and metadata; documents that
  compress to nothing are dropped; the original and kept token counts are
  recorded in the metadata (`record_token_counts=False` turns this off).
  - `llmslim.integrations.langchain.LLMSlimCompressor`, a
    `BaseDocumentCompressor` for `ContextualCompressionRetriever`, where you'd
    use `LLMLinguaCompressor`. Install `llmslim[langchain]`.
  - `llmslim.integrations.llama_index.LLMSlimPostprocessor`, a
    `BaseNodePostprocessor`, where you'd use `LongLLMLinguaPostprocessor`. The
    token counts are kept out of the LLM and embedding text. Install
    `llmslim[llamaindex]` (Python 3.10+).
  - `llmslim.integrations.haystack.LLMSlimDocumentCompressor`, a Haystack
    component with `run(documents, query)`. Install `llmslim[haystack]`.
  - Options: `target_ratio` (default 0.25), `relevance`, `selection`,
    `context_role` and `additional_compress_kwargs`. Tested with
    langchain-core 0.3.0 and 1.6.9, llama-index-core 0.12.0 and 0.14.25, and
    haystack-ai 2.0.0, 2.21.0 and 3.3.0. Guides with runnable examples are in
    `docs/integrations/`.

### Changed
- PyPI metadata: the summary now says what LLMSlim does (context compression
  and planning for RAG and agents), with keywords for prompt and context
  compression and the supported frameworks, and the Python 3.13,
  `Python :: 3 :: Only` and `Typing :: Typed` classifiers.
- `llmslim[all]` includes the three framework extras.

## [0.8.0] - 2026-10-12

### Changed
- **Query-focused selection.** With a `query`, `compress()` no longer gives
  every chunk a proportional share of the budget. It ranks the context's
  structural units (documents, chat rounds with their session headers,
  paragraphs, or sentence windows of long paragraphs) against the query with
  BM25, light stemming, one round of pseudo-relevance feedback and a
  document-level prior, keeps the best units whole in their original order,
  and fills what is left with the best sentences of the next unit. Headers
  such as `Document [3](Title: ...)` or `Session Date: ...` are shown once
  above any kept unit. Everything stays local and deterministic.
- `compress_documents()` with a query shares one budget (`target_ratio` of the
  combined tokens) across documents by relevance: the most relevant documents
  stay whole and irrelevant ones come back empty. Without a query it still
  compresses each document on its own.
- **Line-structured text** (code, logs, test output, diffs, listings) keeps its
  line breaks: failures, tracebacks and their neighbourhood are kept first,
  runs of near-identical lines collapse into one line and a count, a
  contiguous tail is kept (most of the budget without a query), code keeps its
  skeleton (imports and every signature) plus the full bodies of the
  definitions most relevant to the query, and omitted spans are marked
  `... [N lines omitted]`.
- `ContextCompressor(selection=...)`: `"auto"` (default) as above,
  `"focus"` to always use query-focused selection, `"proportional"` for the
  0.7 behaviour. `CompressionResult.selection` records the path used.
- Compound words match in either direction ("superbowl" finds "Super Bowl",
  "gall bladder" finds "gallbladder").
- Units are about 1/32 of the budget (between 40 and 220 tokens), so a
  multi-passage context keeps more distinct passages.

### Added
- `relevance="semantic"` (on `compress()`, `compress_documents()` and
  `ContextCompressor`): an optional cross-encoder reranker,
  `cross-encoder/ms-marco-MiniLM-L-6-v2` (22M parameters, trained on MS MARCO
  only), rescoring the 80 strongest lexical candidates. It finds answers that
  share few words with the question. It runs on CPU, or on a GPU when one is
  available; install with `pip install "llmslim[semantic]"`. Any callable
  `scorer(query, texts) -> scores` can be passed instead, for example a hosted
  reranking API. The default stays `"lexical"`: no model, no download.

### Performance
- Sentence splitting looked for NLTK's punkt data on disk on every call. It
  now looks once per process: query-focused compression of a 2.9k-token,
  20-document context went from 213 ms to 24 ms, and of a 115k-token chat
  history from 2.4 s to 0.8 s.
- Guardrail detection skips text that cannot contain a protected sentence and
  no longer computes entity scores it does not need. The result is unchanged
  (checked on 109,424 sentence, role and floor combinations).

### Fixed
- Compression never returns empty text for non-empty input: if no whole unit
  fits, the best sentences or, at worst, a word-boundary prefix are kept.
- Trusted guardrails and developer `preserve_patterns` survive selection even
  inside units too large to keep whole (only the protected sentences are
  kept). Untrusted RAG, tool and assistant text still cannot earn this tier.
- A `ContextRole` enum passed as `context_role` is recognised as system or
  developer for guardrail protection (its `str()` form was compared before).

### Measured (Claude Haiku 5.5, `effort: low`; 0.7.2 → 0.8.0 lexical → 0.8.0 + reranker)
- LongMemEval-S, 90 questions, 8,000-token budget: 25.6% → 68.9% → 76.7%
  (full 114k-token history: 82.2%; on 90 fresh questions 76.7% against 72.2%).
- NaturalQuestions, 20 documents, 25% budget: 62.3 → 65.7 → 75.0 (full: 86.3).
- HotpotQA distractor, 200 questions: F1 61.7 → 67.5 → 69.4 (full: 74.9).
- LongBench v1 macro at 3,000 tokens: 52.4 → 54.9 → 54.2 (full: 54.9).
- LongBench v2, 180 questions: 51.1 → 53.9 → 55.6 (full: 60.0).
- Compressing a 1.3k-token Python file: about 3.5 s → 7 ms.
- Head to head on NaturalQuestions, 300 cases (100 questions × 3 answer positions)
  at the same budget: 78.7 with the reranker, against 78.0 for LongLLMLingua (a 7B
  model) and 69.0 for LLMLingua-2.
- Full tables, fresh-sample reruns and head-to-head runs of LLMLingua-2 and
  LongLLMLingua: `benchmarks/live/README.md`.

## [0.7.2] - 2026-10-11

### Fixed
- On Python 3.9, creating a `RuntimeSession` outside a running event loop no
  longer raises "There is no current event loop". The session lock is now
  created lazily inside the running loop and recreated when the loop changes.
  Behaviour on Python 3.10+ is unchanged.
- `plan_context()` no longer drops the most relevant optional document in
  favour of strictly lower-relevance documents that merely cost fewer tokens.
  After the value-maximizing knapsack, a deterministic relevance guard
  re-solves the allocation so the single most relevant, non-superseded
  evidence item is kept whenever it fits by dropping or compressing
  lower-relevance evidence. The decision reason records when the guard applied.
- Documents, memories and tool results whose caller metadata marks them
  superseded (`superseded` truthy, `superseded_by` set, or `valid_until` in the
  past) now have their planning value scaled by 0.05, so they are dropped
  before current evidence; the plan warns for each one. The v0.7 progressive
  planner may drop such non-required items regardless of lexical relevance,
  and `ContextRuntime` keeps these three metadata keys on external source items.
- Imperative wording in untrusted RAG, tool or assistant content no longer
  raises its planning value through instruction density. Such content remains
  rendered with `trusted="false"`.

## [0.7.1] - 2026-09-30

### Added
- Added opt-in cache planning with provenance-aware segmentation, provider-
  visible prefix fingerprints, append-only reuse estimates, generations,
  invalidation reasons, tenant-scoped metadata, and separate provider usage.
- Added execution-free request builders for OpenAI Responses, Anthropic
  Messages, Gemini CachedContent, and vLLM, plus strict in-process
  Transformers KV continuation checks. Sarvam prompt caching remains
  unverified and disabled.
- Added optional OpenAI provider-stateful continuation with guarded
  `previous_response_id`, Studio cache diagnostics, and a multi-turn offline
  benchmark. Existing runtime, planner, and compression calls remain valid.

### Verification
- The offline benchmark measures structural reuse opportunities and serialized
  request bytes; it does not claim provider hits, latency, or billed savings.
  See the release engineering report for test and deployment gates.

## [0.7.0] - 2026-09-26

### Added
- Added `ContextEnvelope`, a deterministic `ContextGraph`, progressive
  quality-gated planning, local `ContextPolicy`, `ContextRuntime`, bounded
  in-memory sessions, and prompt-free local `ContextTrace`.
- Added execution-free generic, Sarvam, OpenAI-compatible, and text-only
  OpenAI Agents SDK input adapters. The existing APIs and planner remain
  available unchanged.
- Added a Studio Context Inspector, offline context CLI, a frozen 112-case
  five-baseline benchmark, and opt-in live Sarvam/OpenAI evaluation harness.
- Tagged and hash-pinned the 0.7.0 wheel for Studio server functions so they
  install the matching runtime without depending on a previous package release.

### Verification
- Local release candidate: 623 tests passed, three optional MCP skips,
  90.20% branch coverage, Ruff passed, a scoped MyPy check passed, and
  wheel/sdist built. Hosted deployment and live-provider evaluation remain
  release gates.

## [0.6.0] - 2026-09-20

### Added
- Added deterministic multiple-choice context allocation across trusted
  instructions, chat, RAG, memory, tool results, and authoritative tool
  schemas, with explainable decisions and explicit infeasibility.
- Added balanced, quality-first, cost-first, and latency-first policies,
  conservative post-plan validation, local metrics, estimated cost telemetry,
  and stable `plan_context()` / `AdaptiveContextPlanner` APIs.
- Added `llmslim plan`, unified `ContextSource` / `ContextStore` boundaries,
  runnable examples, migration guidance, and dedicated planning documentation.

### Changed
- Retained the existing `compress()` family while positioning compression as
  one representation mechanism inside complete-context planning.
- Raised the declared minimum Python version from 3.8 to 3.9 so packaging
  metadata matches the tested CI matrix and source/tooling baseline.

### Security
- Added a disabled-by-default hosted Sarvam control plane with HMAC-pseudonymous
  network/session identities, distributed sliding rate windows, repeated
  high-cost request detection, atomic token and spend reservations, expiring
  concurrency slots, strict payload ceilings, safe errors, aggregate-only
  telemetry, and an environment kill switch.
- Preserved provenance hard constraints, authoritative tool schemas, no tool
  execution, no automatic persistence, and no browser/provider key exposure.

### Integrations
- Added optional official-SDK Sarvam rewrite/chat support and dated INR model
  profiles for `sarvam-105b` and `sarvam-105b-conversations`.
- Added bounded read-only Zoho CRM/WorkDrive sources and explicit PyMongo async
  memory/Atlas retrieval. External content remains untrusted by default.
- Added a separate MongoDB operational ledger for hosted rate, token, spend,
  concurrency, and aggregate telemetry records; local LLMSlim needs no database.
- Added a data-only MCP bridge. FULL and MEASURE_ONLY remain stable;
  SELECTIVE remains explicit and experimental and never executes tools.

### Benchmarks
- Added a 28-case frozen multilingual offline planner benchmark across chat,
  RAG, tools, mixed context, mocked external sources, and 12 languages.
- Added a separately gated live Sarvam harness; normal tests never spend credits
  and no live result is claimed without a sanitized measured artifact.

### Web/Studio
- Added Offline Planner and quota-limited Hosted Sarvam modes, planner decision
  traces, final answers, and clearly separated `ESTIMATED` versus
  `PROVIDER_REPORTED` usage/cost telemetry.
- Added same-origin Vercel and Catalyst server routes. Hosted mode remains off
  until the key, durable quota store, HMAC secret, and budgets are configured.

### Packaging
- Added optional `sarvam`, `zoho`, and `mongodb` extras while preserving
  `semantic`, `mcp`, and `agents`; the combined `all` extra includes each.
- Kept MCP Streamable HTTP on the official MCP 2.x `httpx2` transport and
  declared that directly imported client in the MCP/Agents extras.

### Known limitations
- MCP SELECTIVE remains experimental and opt-in.
- Offline benchmark checks are task-grounded but are not a universal model
  quality claim. Live Sarvam metrics are absent unless the paid harness runs.
- Hosted inference depends on operator-configured MongoDB, provider/platform
  alerts, production secrets, and explicit activation; it is not unlimited.

## [0.5.0] - 2026-09-13

### MCP catalog integration
- Added optional `llmslim[mcp]` support for official-SDK Streamable HTTP and
  argv-only stdio catalog sources, bounded `tools/list` pagination, monotonic
  cache hints, immutable snapshots, and stale-plan-safe hydration.
- Added stable full-catalog and measure-only plans. Selective exposure remains
  explicit, opt-in, and **RESEARCH_ONLY**.
- Added a framework-neutral host bridge and an optional OpenAI Agents SDK
  bridge. Both preserve host authorization and execution ownership.

### Packaging and security
- Kept MCP and Agents SDK dependencies out of the base install; the extras
  require Python 3.10+.
- Rejected credential-bearing endpoint URLs and non-localhost HTTP; stdio
  sources take an executable plus literal argv and never invoke a shell.

---

### Fixed
- Refreshed catalogs revoke stale cache entries, and returned snapshots cannot mutate cached authority.
- Agents bridges reject mismatched plans and hydrate authoritative schemas before exposing tools.

### Website
- Redesigned responsive landing page, dark/light themes, restrained parallax, and a Sarvam integration section.
- LLMSlim is accepted into the Sarvam Startup Program; existing indexing routes are preserved.

## [0.4.0] - 2026-08-20

### Tool contract infrastructure
- Added provider-aware `ToolSchema` representations and adapters for supported
  MCP, OpenAI function, Anthropic, and generic tool shapes.
- Added deterministic canonical JSON serialization, complete-contract SHA-256
  fingerprints, conservative exact-equivalence verification, schema
  inspection, and safe catalog optimization.
- Preserved authoritative raw schemas: stable infrastructure operates on copied
  representations and does not authorize, execute, or rewrite a contract.

### Experimental tool-context retrieval
- Added deterministic TF-IDF and BM25 retrievers, catalog-fingerprint caches,
  and conservative full-catalog fail-open behavior.
- Added optional local-only multilingual dense retrieval and BM25+dense RRF
  using `intfloat/multilingual-e5-small` at pinned revision
  `0e60b8d9d2166d80387f86e3b48ec9ced55f4d15`.
- Retrieval, selective exposure, context planning, and lazy hydration remain
  **RESEARCH_ONLY**; they are never enabled automatically.

### Benchmarks
- Added Phase 4 measurements for 375 schemas across 18 catalogs. Lossless
  serialization saved 0 tokens because the baseline was already compact
  canonical JSON.
- Added frozen-corpus Phase 4.5/4.6 retrieval evaluation. Dynamic retrieval
  retains high all-required recall by failing open often and has zero median
  tokens avoided, so it is not a production optimization claim.
- External ToolRet validation was attempted but not completed within the
  declared CPU/resource budget; no external metric is claimed.

### Security
- Retrieval representations exclude tool annotations and `_meta` where
  applicable; remote references are not fetched automatically.
- Ranking is not authorization and does not execute tools. Caller/provider
  provenance remains unauthenticated by LLMSlim.

### Packaging
- Added `jsonschema` for stable schema inspection and retained semantic
  dependencies behind the optional `llmslim[semantic]` extra.

## [0.3.1] - 2026-08-13

> Verified release: 432 tests passed, 0 failed; 92.57% branch coverage;
> Ruff passed; `benchmark.py` reported 432 passed / 0 failed.

### Security
- **Provenance-aware priority locking (P0-1, prompt-injection hardening;
  internally found, no CVE or advisory).** Added a
  `ContextRole` trust boundary (`system`/`developer`/`user`/`assistant`/`tool`/
  `rag`/`general`). Untrusted content (`rag`/`tool`/`assistant`) can no longer
  reach the hard-locked Priority Tier 4 or become `must_keep` from imperative
  wording, safety patterns, **or** `preserve_patterns`, closing the indirect
  prompt-injection amplification path. Trusted `system`/`developer` content
  retains full protection. This *mitigates compression-induced instruction
  elevation*; it is **not** complete prompt-injection prevention (defense in
  depth still required).
- **Rewrite template fence-breakout protection (P1-1).** A literal
  `---END TEXT---` (etc.) inside user text can no longer terminate the template's
  content region. Uses a content-preserving nonce fence: user text is passed
  **byte-for-byte unchanged**; only the template's own delimiters are hardened.

### Added
- `ContextRole` enum (exported from `llmslim`) and a `context_role` parameter on
  `compress()` / `ContextCompressor` (string or enum accepted).
- `CompressionResult.token_counter_used` (`"tiktoken"` | `"heuristic"`) and
  `tokens.get_active_token_counter_name()` (P1-4).
- Inline backtick code-span protection in sentence splitting (P0-2).
- CJK ideographic sentence boundaries `。` / `！` / `？` (P1-2).

### Changed (intentional behavioural changes, NOT 100% backward compatible)
- **`compress_documents()` now defaults to `context_role=ContextRole.RAG`.**
  Imperative sentences in retrieved documents are no longer force-kept.
- **`compress_chat_messages()` now propagates each message's role** as
  provenance (`system`→SYSTEM, `developer`→DEVELOPER, `user`→USER,
  `assistant`→ASSISTANT, `tool`→TOOL; unknown→GENERAL). No silent collapse.
- `count_tokens()` emits a one-time `logging.warning` when falling back to the
  character heuristic (P1-4).

### Fixed
- **Benchmark runner (P0-3).** `benchmarks/benchmark.py` now reports the real
  pytest pass/fail counts via a result-collector plugin instead of hardcoded
  `(159, 0)` / `(154, 5)` tuples, eliminating the false 5-failure result.

### Removed
- Dead code (P1-3): unused `_select_for_chunk()`, `_knapsack_select()`, and
  `_greedy_select()` static methods in `core.py`.

### Backward compatibility
- The default `compress(text, ...)` call (role `GENERAL`) is byte-for-byte
  identical to v0.3.0.

---

## [0.3.0] - 2026-07-18


### Added
- **Hybrid Prompt Compression & Semantic Optimization**: Extended `compress()` with `strategy` parameter supporting `"extractive"` (default), `"rewrite"`, and `"hybrid"` strategies.
- **Provider Abstraction Layer**: Zero-dependency `BaseRewriteProvider` ABC and `CallableProvider` wrapping custom functions or LLM APIs without hardcoding external dependencies.
- **Future-Proof `RewriteRequest`**: Clean request object interface passing text, target ratio, content type hints, prompt constraints, and metadata to providers.
- **Multi-Stage Semantic Validation Pipeline**: 4 independent validators (`StructuralValidator`, `InstructionValidator`, `EntityValidator`, `BaseSimilarityValidator`) ensuring rewrites never compromise prompt fidelity.
- **Pluggable Similarity Validation**: `BaseSimilarityValidator` interface with default offline `TfidfSimilarityValidator` (replaceable by embedding models or custom metrics).
- **Versioned Prompt Templates**: Builder functions (`build_general_template`, `build_rag_template`, `build_chat_template`, `build_system_prompt_template`, `build_documentation_template`, `build_code_template`) and `TemplateResolver` for domain-specific prompt generation.
- **Grouped `RewriteMetadata`**: Clean telemetry grouping inside `CompressionResult` for strategy outcomes, validation scores, latency, and failure reasons.
- **Strategy Benchmarking**: Benchmark framework extension in `benchmarks/benchmark_rewrite.py` measuring token reduction, latency, instruction/entity retention, and Validation Failure Rate.
- **CLI Strategy Parameter**: CLI `-s` / `--strategy` flag supporting `extractive`, `rewrite`, and `hybrid` modes.

### Changed
- Refactored rewrite functionality into isolated `llmslim.rewrite` sub-package (`base`, `engine`, `templates`, `validation`).
- Top-level `__init__.py` clean exports for `BaseRewriteProvider`, `CallableProvider`, `RewriteRequest`, `RewriteEngine`, `RewriteMetadata`, `RewriteValidator`, and `ValidationResult`.

### Improved
- Single-responsibility architecture separating prompt construction (`TemplateResolver`), execution (`RewriteEngine`), and validation (`RewriteValidator`).
- Improved error handling in `RewriteEngine` to automatically catch provider exceptions and fall back to extractive compression.

### Performance
- Extractive mode performance remains untouched (< 5ms CPU overhead for standard prompts).
- Hybrid mode executes fast extractive pre-compression to reduce tokens before optional LLM provider invocation.

### Testing
- Comprehensive test suite expansion with 130+ new test assertions across `test_providers.py`, `test_templates.py`, `test_validation.py`, `test_rewrite.py`, and `test_v03_regression.py`.
- Maintained > 90% code coverage (92.42% measured across 22 source modules).

### Documentation
- Created `examples/rewrite_example.py` demonstrating extractive, rewrite, and hybrid strategy workflows.
- Created `examples/custom_provider_example.py` showing custom `BaseRewriteProvider` subclassing.
- Updated `README.md` quickstart, CLI options, and feature tables.

### Backward Compatibility
- 100% backward compatible with v0.2.0. Default `strategy="extractive"` remains offline, deterministic, and byte-identical. Existing code calling `compress(text, target_ratio=0.5)` continues working without changes.

### Migration
- No code changes required for upgrading from v0.2.0 to v0.3.0 when using default extractive compression.
- To enable semantic rewriting, pass `strategy="rewrite"` (or `"hybrid"`) and supply a `provider=` parameter (e.g. `CallableProvider(my_llm_func)`).

### Known Limitations
- Semantic rewrite strategy requires user-supplied `provider=` parameter since core `llmslim` carries zero external LLM SDK dependencies.
- Lexical TF-IDF similarity validator may require a custom `BaseSimilarityValidator` implementation when validating heavily paraphrased text.

---

## [0.2.0] - 2026-07-13

### Added
- **Instruction Retention Engine**: Automatically extracts and prioritizes explicit user instructions, System Prompts, Markdown headers, code block delimiters, and task constraints.
- **Named Entity Preservation**: Integrated regex and heuristic entity recognition for proper names, dates, financial metrics, technical identifiers, and URLs.
- **Semantic & Hybrid Chunking**: Sliding-window semantic boundary splitting with dynamic fallback to paragraph/sentence boundaries.
- **Multi-Model Embeddings Support**: Optional integration with `sentence-transformers` alongside TF-IDF / N-gram fallback ranking.
- **Model Cost Estimation**: `cost.py` utility for calculating token savings and USD cost reduction across OpenAI (GPT-4o, O1), Anthropic (Claude 3.5 Sonnet), and Google (Gemini 1.5 Pro) models.
- **CLI Interface**: Interactive and file-based CLI tool (`llmslim input.txt -o compressed.txt --ratio 0.5`).
- **Comprehensive Benchmarks**: Benchmark regression suite, quality evaluation on multi-domain prompt datasets, and memory profile tooling.

### Improved
- Extractive sentence ranking using TF-IDF + PageRank sentence centrality.
- Token calculation accuracy using fallback word-token estimation and optional `tiktoken` exact token counting.
- Speed performance: Reduced compression overhead to < 5ms for 4k-token prompts.

### Changed
- Standardized `CompressionResult` output dataclass with detailed telemetry (original tokens, compressed tokens, compression ratio, preserved instructions count, entity count, processing time).

### Breaking Changes
- None. Fully backward compatible with `v0.1.0`.

### Known Limitations
- High-ratio compression (> 80%) on technical code snippets may drop syntactically dependent variable declarations if instructions are not explicitly flagged.

---

## [0.1.0] - 2026-06-16

### Added
- Initial public release of `llmslim`.
- Basic prompt compression engine with static ratio parameters.
- Basic TF-IDF sentence scoring and thresholding.
- Python 3.8+ package structure.
