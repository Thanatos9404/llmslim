"""``llmslim serve``: LLMSlim memory and context over HTTP, for apps in any language.

``pip install "llmslim[server]"`` and run ``llmslim serve``. One process and one SQLite file, no model calls. The
JSON API mirrors :class:`llmslim.memory.Memory`:

====================================  =====================================================================
``POST   /v1/memories``               store messages verbatim, after the screen (``messages``, ``user_id``/``agent_id``/``run_id``)
``GET    /v1/memories``               list a scope's messages, oldest first (``?user_id=...&limit=&offset=``)
``GET    /v1/memories/{id}``          one message
``PATCH  /v1/memories/{id}``          correct its ``content`` or ``metadata``
``DELETE /v1/memories/{id}``          delete one message
``DELETE /v1/memories?user_id=...``   delete a whole scope
``POST   /v1/memories/search``        the messages that answer ``query`` within ``budget`` tokens (``explain`` says why;
                                      ``fill``, ``min_relevance`` and ``shares`` as on ``Memory.search``)
``POST   /v1/context/fit``            shrink ``text`` to ``budget`` tokens around an optional ``query``
``POST   /v1/chat/completions``       OpenAI-compatible chat with memory, when started with an upstream (experimental)
``GET    /v1/models``                 the upstream's models, when started with an upstream (experimental)
``GET    /healthz``                   liveness, without authentication
====================================  =====================================================================

Every ``/v1`` route needs ``Authorization: Bearer <key>`` when API keys are configured (``--api-key`` or
``LLMSLIM_API_KEYS``). Without keys the server only binds to the loopback interface, and it answers only requests
addressed to this machine by name (``localhost``, ``127.0.0.1``, ``[::1]``, or a host given with ``--allowed-host``)
that no other web page sent, so a page the user opens can neither reach it through DNS rebinding nor post to it. Keys
give full access to every scope, so call the server from your backend, never from a browser.

What is stored goes through the memory's screen first (``--screen``, or the ``screen`` of the ``Memory`` given to
:func:`create_app`): by default credentials and card numbers are stored as ``[REDACTED:<kind>]``. When the screen
changed or refused a message, the answer to ``POST /v1/memories`` says so in ``screened``: kinds and positions, never
the values. The screen is the server's; a request can't turn it off.

Token budgets are counted with tiktoken's ``cl100k_base`` unless the server is started with ``--model`` or a search
or fit request names a ``model``: then they are counted the way that model's family counts (see
:func:`llmslim.tokens.token_counter_for`). Name the model for Claude, whose prompts hold more tokens than
``cl100k_base`` counts.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import (
    Any,
    AsyncIterator,
    Awaitable,
    Callable,
    Dict,
    List,
    Mapping,
    Optional,
    Sequence,
    TypedDict,
)
from urllib.parse import urlsplit

from ._fit import fit_text
from ._local_http import BearerKeys, HostGuard, policy_for, read_json_object
from ._local_http import HTTPError as _HTTPError
from ._openai_chat import (
    DEFAULT_MEMORY_BUDGET,
    DEFAULT_READ_TIMEOUT,
    UPSTREAM_KEY_ENV,
    UPSTREAM_URL_ENV,
    ChatRelay,
    ChatUpstream,
)
from .memory import Memory
from .memory._core import storage_target
from .memory._errors import UNAVAILABLE_MESSAGE, store_unavailable
from .memory._screen import PRESETS as SCREENS
from .memory._screen import ScreenOption
from .memory.mongo import _scrub, _url_secrets
from .tokens import (
    TokenCounter,
    count_tokens,
    get_active_token_counter_name,
    token_counter_for,
    use_token_counter,
)

logger = logging.getLogger("llmslim.server")

DEFAULT_DB = Path.home() / ".llmslim" / "memory.db"
DEFAULT_PORT = 8080
MAX_BODY_BYTES = 1_000_000
MAX_BUDGET = 100_000
MAX_LIST = 1_000
# Messages one POST /v1/memories may store. The body cap alone let tiny messages number in the tens of thousands, each
# a stored row and a read-back. Twice what `llmslim import` writes at a time, and the chat endpoint's own cap.
MAX_MESSAGES = 1_000
MIN_KEY_LENGTH = 16
_SCOPE_KEYS = ("user_id", "agent_id", "run_id")
_RELEVANCE = ("lexical", "semantic")
# Longest model name a request may give to count its budget by; real names are far shorter.
_MAX_MODEL_NAME = 200


_MODEL_HELP = (
    "Count token budgets the way this model does, such as claude-sonnet-4-5 or gpt-4o. Without it they are counted "
    "with tiktoken's cl100k_base, which counts fewer tokens than Claude does: name the model when the text goes to "
    "a Claude model. A name that is not recognised counts the default way."
)


def _missing_server_extra() -> ImportError:
    return ImportError(
        'The LLMSlim server needs Starlette and Uvicorn: pip install "llmslim[server]"'
    )


def create_app(
    memory: Memory,
    *,
    api_keys: Sequence[str] = (),
    max_body_bytes: int = MAX_BODY_BYTES,
    max_budget: int = MAX_BUDGET,
    allowed_hosts: Optional[Sequence[str]] = None,
    chat: Optional[ChatUpstream] = None,
) -> Any:
    """A Starlette app that serves ``memory`` over the JSON API above.

    Args:
        memory: The memory to serve, e.g. ``Memory("memory.db")``.
        api_keys: Bearer keys that may call ``/v1``. Empty means no authentication: only for loopback use.
        max_body_bytes: Largest request body accepted (413 above it).
        max_budget: Largest token budget a request may ask for.
        allowed_hosts: Host names the server answers to besides ``localhost``, 127.0.0.0/8 and ``::1``; ``["*"]``
            for any. By default, a server without API keys answers only loopback names and refuses requests that
            another web page sent (403), and a server with keys answers any host. Set it with keys to pin the names
            your deployment is reached by.
        chat: Turns on ``POST /v1/chat/completions`` and ``GET /v1/models``, forwarded to this OpenAI-compatible
            upstream with recalled memory added and new turns stored (experimental; see ``docs/SERVER.md``).
            Without it those routes answer 404.
    """
    try:
        from starlette.applications import Starlette
        from starlette.concurrency import run_in_threadpool
        from starlette.exceptions import HTTPException
        from starlette.middleware import Middleware
        from starlette.requests import ClientDisconnect, Request
        from starlette.responses import JSONResponse
        from starlette.routing import Route
    except ImportError as error:  # pragma: no cover - exercised only without the extra
        raise _missing_server_extra() from error

    from . import __version__

    keys = BearerKeys(api_keys)
    policy = policy_for(allowed_hosts, keyed=bool(keys))

    relay = ChatRelay(memory, chat, max_budget=max_budget) if chat is not None else None

    def authorized(request: Request) -> bool:
        return keys.accepts(request.headers.get("authorization"))

    async def body(request: Request) -> Dict[str, Any]:
        # NaN and Infinity are not JSON: a stored one could never be sent back, so every read of its scope failed.
        return await read_json_object(request, max_body_bytes, strict=True)

    def budget_of(value: Any, default: int) -> int:
        if value is None:
            return default
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= max_budget:
            raise _HTTPError(
                400, "invalid_request", f"budget must be a whole number from 1 to {max_budget}"
            )
        return value

    def counter_of(value: Any) -> Optional[TokenCounter]:
        """The counter a request's ``model`` names, or ``None`` (the memory's own) when it names none."""
        if value is None:
            return None
        if not isinstance(value, str) or not value.strip() or len(value) > _MAX_MODEL_NAME:
            raise _HTTPError(
                400,
                "invalid_request",
                f"model must be a model name of at most {_MAX_MODEL_NAME} characters",
            )
        return token_counter_for(value)

    def counter_name(counter: Optional[TokenCounter]) -> str:
        with use_token_counter(counter):
            return get_active_token_counter_name()

    def endpoint(
        handler: Callable[[Request], Awaitable[Any]], status: int = 200
    ) -> Callable[[Request], Awaitable[JSONResponse]]:
        async def run(request: Request) -> JSONResponse:
            if not authorized(request):
                return JSONResponse(
                    {"error": {"type": "unauthorized", "message": "missing or invalid API key"}},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )
            try:
                return JSONResponse(await handler(request), status_code=status)
            except _HTTPError as error:
                return JSONResponse(
                    {"error": {"type": error.kind, "message": error.message}}, error.status
                )
            except ImportError as error:
                return JSONResponse({"error": {"type": "unavailable", "message": str(error)}}, 501)
            except ClientDisconnect:
                # The client went away before its body arrived: nothing ran and no one reads the answer.
                logger.info("%s %s: the client disconnected", request.method, request.url.path)
                return JSONResponse(
                    {"error": {"type": "invalid_request", "message": "the client disconnected"}},
                    400,
                )
            except (ValueError, TypeError, OverflowError) as error:
                # A value of the wrong type or out of range (a timestamp past year 9999, a message that is a
                # number) is the caller's mistake: a 400 that says so, not a 500.
                return JSONResponse(
                    {"error": {"type": "invalid_request", "message": str(error)}}, 400
                )
            except Exception as error:
                if store_unavailable(error):
                    # The database is down or unreachable (restarting, a network cut): a 503 the client can retry.
                    # The driver's message names hosts, so it stays out of the answer and the log.
                    logger.warning(
                        "memory store unavailable (%s): answered 503", type(error).__name__
                    )
                    return JSONResponse(
                        {"error": {"type": "store_unavailable", "message": UNAVAILABLE_MESSAGE}},
                        503,
                        headers={"Retry-After": "5"},
                    )
                logger.exception("%s %s failed", request.method, request.url.path)
                return JSONResponse(
                    {"error": {"type": "server_error", "message": "the request failed"}}, 500
                )

        return run

    async def add(request: Request) -> Dict[str, Any]:
        payload = await body(request)
        if "messages" not in payload:
            raise _HTTPError(400, "invalid_request", "messages is required")
        messages = payload["messages"]
        if isinstance(messages, list) and len(messages) > MAX_MESSAGES:
            # Counted as sent, empty ones included, and refused whole: nothing of the request is stored.
            raise _HTTPError(
                400,
                "invalid_request",
                f"messages has more than {MAX_MESSAGES} items; send at most {MAX_MESSAGES} per request",
            )
        metadata = payload.get("metadata")
        if metadata is not None and not isinstance(metadata, dict):
            raise _HTTPError(400, "invalid_request", "metadata must be an object")
        items = await run_in_threadpool(
            memory.add,
            messages,
            timestamp=payload.get("timestamp"),
            metadata=metadata,
            **_scope(payload),
        )
        stored: Dict[str, Any] = {"items": [item.to_dict() for item in items]}
        screened = getattr(items, "screened", ())
        if screened:  # what the screen masked or refused: kinds and positions, never the values
            stored["screened"] = [entry.to_dict() for entry in screened]
        return stored

    async def list_items(request: Request) -> Dict[str, Any]:
        query = request.query_params
        limit = _bounded(query.get("limit"), "limit", 100, 1, MAX_LIST)
        offset = _bounded(query.get("offset"), "offset", 0, 0, 10**9)
        items = await run_in_threadpool(
            memory.get_all, since=query.get("since"), until=query.get("until"), **_scope(query)
        )
        page = items[offset : offset + limit]
        return {
            "items": [item.to_dict() for item in page],
            "total": len(items),
            "offset": offset,
            "limit": limit,
        }

    async def get_item(request: Request) -> Dict[str, Any]:
        item = await run_in_threadpool(memory.get, request.path_params["memory_id"])
        if item is None:
            raise _HTTPError(404, "not_found", "no stored message has that id")
        return item.to_dict()

    async def update_item(request: Request) -> Dict[str, Any]:
        payload = await body(request)
        content, metadata = payload.get("content"), payload.get("metadata")
        if content is None and metadata is None:
            raise _HTTPError(400, "invalid_request", "send content, metadata or both")
        if content is not None and not isinstance(content, str):
            raise _HTTPError(400, "invalid_request", "content must be text")
        if metadata is not None and not isinstance(metadata, dict):
            raise _HTTPError(400, "invalid_request", "metadata must be an object")
        item = await run_in_threadpool(
            memory.update, request.path_params["memory_id"], content, metadata=metadata
        )
        if item is None:
            raise _HTTPError(404, "not_found", "no stored message has that id")
        return item.to_dict()

    async def delete_item(request: Request) -> Dict[str, Any]:
        if not await run_in_threadpool(memory.delete, request.path_params["memory_id"]):
            raise _HTTPError(404, "not_found", "no stored message has that id")
        return {"deleted": 1}

    async def delete_scope(request: Request) -> Dict[str, Any]:
        scope = _scope(request.query_params)
        if not scope:
            raise _HTTPError(
                400, "invalid_request", "name the scope to delete: user_id, agent_id or run_id"
            )
        return {"deleted": await run_in_threadpool(memory.delete_all, **scope)}

    async def search(request: Request) -> Dict[str, Any]:
        payload = await body(request)
        relevance = payload.get("relevance")
        if relevance is not None and relevance not in _RELEVANCE:
            raise _HTTPError(
                400, "invalid_request", f"relevance must be one of {', '.join(_RELEVANCE)}"
            )
        explain = payload.get("explain")
        if explain is not None and not isinstance(explain, bool):
            raise _HTTPError(400, "invalid_request", "explain must be true or false")
        fill = payload.get("fill")
        if fill is not None and not isinstance(fill, bool):
            raise _HTTPError(400, "invalid_request", "fill must be true or false")
        floor = payload.get("min_relevance")
        if floor is not None and (isinstance(floor, bool) or not isinstance(floor, (int, float))):
            raise _HTTPError(400, "invalid_request", "min_relevance must be a number from 0 to 1")
        shares = payload.get("shares")
        if shares is not None and not isinstance(shares, dict):
            raise _HTTPError(
                400, "invalid_request", "shares must be an object of a role and its share"
            )
        counter = counter_of(payload.get("model"))
        context = await run_in_threadpool(
            lambda: memory.search(
                payload.get("query", ""),
                budget=budget_of(payload.get("budget"), memory.budget),
                relevance=relevance,
                since=payload.get("since"),
                until=payload.get("until"),
                explain=bool(explain),
                fill=fill,
                min_relevance=floor,
                shares=shares,
                token_counter=counter,
                **_scope(payload),
            )
        )
        found = context.to_dict()
        if counter is not None:  # the request named a model: say how its tokens were counted
            found["token_counter"] = counter_name(counter)
        return found

    async def fit(request: Request) -> Dict[str, Any]:
        payload = await body(request)
        text, query = payload.get("text"), payload.get("query")
        if not isinstance(text, str):
            raise _HTTPError(400, "invalid_request", "text must be a string")
        if query is not None and not isinstance(query, str):
            raise _HTTPError(400, "invalid_request", "query must be a string")
        budget = budget_of(payload.get("budget"), 2000)
        named = counter_of(payload.get("model"))
        counter = getattr(memory, "token_counter", None) if named is None else named
        fitted = await run_in_threadpool(
            lambda: fit_text(text, budget, query, token_counter=counter)
        )
        with use_token_counter(counter):
            result = {
                "text": fitted,
                "tokens": count_tokens(fitted),
                "original_tokens": count_tokens(text),
            }
            if named is not None:  # the request named a model: say how its tokens were counted
                result["token_counter"] = get_active_token_counter_name()
        return result

    async def info(request: Request) -> Dict[str, Any]:
        return {
            "name": "llmslim",
            "version": __version__,
            "budget": memory.budget,
            "max_budget": max_budget,
        }

    async def health(request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    async def memories(request: Request) -> JSONResponse:
        if request.method == "POST":
            return await endpoint(add, 201)(request)
        if request.method == "DELETE":
            return await endpoint(delete_scope)(request)
        return await endpoint(list_items)(request)

    async def memory_item(request: Request) -> JSONResponse:
        # HEAD comes with GET (Starlette adds it) and is answered as GET, without the body.
        handler = {"GET": get_item, "HEAD": get_item, "PATCH": update_item, "DELETE": delete_item}
        return await endpoint(handler[request.method])(request)

    def chat_route(handler: Callable[[Request, ChatRelay], Awaitable[Any]]) -> Callable[..., Any]:
        async def run(request: Request) -> Any:
            if not authorized(request):
                return JSONResponse(
                    {"error": {"type": "unauthorized", "message": "missing or invalid API key"}},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )
            if relay is None:
                message = (
                    "the chat endpoint is off: start llmslim serve with --upstream-url "
                    f"(or {UPSTREAM_URL_ENV}) to turn it on"
                )
                return JSONResponse({"error": {"type": "not_found", "message": message}}, 404)
            try:
                return await handler(request, relay)
            except _HTTPError as error:
                return JSONResponse(
                    {"error": {"type": error.kind, "message": error.message}}, error.status
                )
            except Exception:
                # As on the other routes: a JSON 500, with the traceback in the log only (it was Starlette's
                # plain-text "Internal Server Error").
                logger.exception("%s %s failed", request.method, request.url.path)
                return JSONResponse(
                    {"error": {"type": "server_error", "message": "the request failed"}}, 500
                )

        return run

    async def chat_completions(request: Request, relay: ChatRelay) -> Any:
        payload = await read_json_object(request, max_body_bytes, strict=True)
        return await relay.complete(payload, request.headers)

    async def models(request: Request, relay: ChatRelay) -> Any:
        return await relay.models()

    @asynccontextmanager
    async def lifespan(app: Any) -> AsyncIterator[None]:
        yield
        if relay is not None:
            await relay.aclose()

    routes = [
        Route("/healthz", health, methods=["GET"]),
        Route("/v1/info", endpoint(info), methods=["GET"]),
        Route("/v1/memories", memories, methods=["GET", "POST", "DELETE"]),
        Route("/v1/memories/search", endpoint(search), methods=["POST"]),
        Route("/v1/memories/{memory_id}", memory_item, methods=["GET", "PATCH", "DELETE"]),
        Route("/v1/context/fit", endpoint(fit), methods=["POST"]),
        Route("/v1/chat/completions", chat_route(chat_completions), methods=["POST"]),
        Route("/v1/models", chat_route(models), methods=["GET"]),
    ]

    def forbidden(message: str) -> tuple[bytes, str]:
        body = {"error": {"type": "forbidden", "message": message}}
        return json.dumps(body).encode("utf-8"), "application/json"

    async def routing_error(request: Request, error: Exception) -> JSONResponse:
        # Starlette's own answers for a path no route has (404) and a method its route doesn't take (405, with
        # Allow), in the server's error format instead of plain text.
        status = getattr(error, "status_code", 400)
        kind, message = {
            404: ("not_found", "no such route"),
            405: ("method_not_allowed", f"{request.method} is not allowed on this route"),
        }.get(status, ("invalid_request", "the request failed"))
        return JSONResponse(
            {"error": {"type": kind, "message": message}},
            status,
            headers=getattr(error, "headers", None),
        )

    async def unhandled(request: Request, error: Exception) -> JSONResponse:
        # A failure outside a route's own error handling still answers in the server's error format; Starlette
        # re-raises the error afterwards, so the traceback goes to the server's log.
        return JSONResponse(
            {"error": {"type": "server_error", "message": "the request failed"}}, 500
        )

    return Starlette(
        routes=routes,
        lifespan=lifespan,
        middleware=[Middleware(HostGuard, policy=policy, reject=forbidden)],
        exception_handlers={HTTPException: routing_error, Exception: unhandled},
    )


class _Scope(TypedDict, total=False):
    user_id: str
    agent_id: str
    run_id: str


def _scope(source: Mapping[str, Any]) -> _Scope:
    scope: _Scope = {}
    for key in _SCOPE_KEYS:
        value = source.get(key)
        if value is None or value == "":
            continue
        if not isinstance(value, str):
            raise _HTTPError(400, "invalid_request", f"{key} must be a string")
        scope[key] = value  # type: ignore[literal-required]
    return scope


def _bounded(value: Optional[str], name: str, default: int, low: int, high: int) -> int:
    if value is None:
        return default
    if not value.isdigit() or not low <= int(value) <= high:
        raise _HTTPError(
            400, "invalid_request", f"{name} must be a whole number from {low} to {high}"
        )
    return int(value)


def is_loopback(host: str) -> bool:
    """True for hosts only this machine can reach: localhost, 127.0.0.0/8 and ::1."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def api_keys_from(
    values: Sequence[str],
    environ: Mapping[str, str] = os.environ,
    *,
    variable: str = "LLMSLIM_API_KEYS",
) -> List[str]:
    """API keys from ``--api-key`` flags, else from the ``variable`` environment variable (comma-separated)."""
    raw = list(values) or environ.get(variable, "").split(",")
    keys = [key.strip() for key in raw if key.strip()]
    short = [key for key in keys if len(key) < MIN_KEY_LENGTH]
    if short:
        raise ValueError(
            f"API keys must be at least {MIN_KEY_LENGTH} characters; generate one with: llmslim serve --new-key"
        )
    return keys


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="llmslim serve", description="Serve LLMSlim memory and context over HTTP."
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("LLMSLIM_HOST", "127.0.0.1"),
        help="Interface to bind (default 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("LLMSLIM_PORT", DEFAULT_PORT)),
        help=f"Port (default {DEFAULT_PORT}).",
    )
    parser.add_argument(
        "--db",
        default=os.environ.get("LLMSLIM_MEMORY_DB") or str(DEFAULT_DB),
        help=f"SQLite file, postgresql:// or mongodb:// URL for the memory (env LLMSLIM_MEMORY_DB; default {DEFAULT_DB}).",
    )
    parser.add_argument(
        "--api-key",
        action="append",
        default=[],
        help="A bearer key clients must send; repeat for several (env LLMSLIM_API_KEYS, comma-separated).",
    )
    parser.add_argument(
        "--budget", type=int, default=2000, help="Default token budget for search (default 2000)."
    )
    add_screen_argument(parser)
    parser.add_argument("--model", default=None, metavar="MODEL", help=_MODEL_HELP)
    parser.add_argument(
        "--fill",
        action="store_true",
        help="Fill the budget of every search that does not say otherwise: what the matches leave goes to the remaining messages, as in 0.12 "
        "and earlier. By default only messages that bear on the question are returned.",
    )
    parser.add_argument(
        "--min-relevance",
        type=float,
        default=None,
        metavar="SHARE",
        help="Relevance floor from 0 to 1: return a message only when it scores at least this share of the best "
        "match, and select from a history that would fit the budget too (default: no floor).",
    )
    parser.add_argument(
        "--allowed-host",
        action="append",
        default=[],
        metavar="HOST",
        help="A host name clients reach the server by, besides localhost, 127.0.0.1 and ::1; repeat for several, "
        "or * for any (env LLMSLIM_ALLOWED_HOSTS, comma-separated). Without an API key, requests to other names "
        "are refused (they are how DNS rebinding reaches a local server); with keys, every name is accepted "
        "unless you set this.",
    )
    parser.add_argument(
        "--new-key", action="store_true", help="Print a new random API key and exit."
    )
    chat = parser.add_argument_group(
        "chat endpoint (experimental)",
        "POST /v1/chat/completions: an OpenAI-compatible endpoint that adds memory to any client. Off unless an "
        f"upstream is set. The upstream's key is read from {UPSTREAM_KEY_ENV} only, never from a flag.",
    )
    chat.add_argument(
        "--upstream-url",
        default=os.environ.get(UPSTREAM_URL_ENV) or None,
        metavar="URL",
        help="OpenAI-compatible base URL to forward chat requests to, such as https://api.openai.com/v1 "
        f"(env {UPSTREAM_URL_ENV}). Turns the chat endpoint on.",
    )
    chat.add_argument(
        "--memory-budget",
        type=int,
        default=None,
        metavar="TOKENS",
        help=f"Most tokens of recalled memory added to a chat request (default {DEFAULT_MEMORY_BUDGET}).",
    )
    chat.add_argument(
        "--store-only",
        action="store_true",
        help="Store each chat turn but never add recalled memory: requests reach the upstream as the client sent "
        "them, so every prompt-cache prefix is kept.",
    )
    chat.add_argument(
        "--upstream-timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help="Seconds to wait for the upstream to start answering, and between streamed chunks "
        f"(default {DEFAULT_READ_TIMEOUT:g}).",
    )
    return parser


def chat_upstream_from(
    args: argparse.Namespace, environ: Mapping[str, str] = os.environ
) -> Optional[ChatUpstream]:
    """The chat endpoint's configuration from parsed ``llmslim serve`` arguments, or ``None`` when it is off.

    Raises:
        ValueError: The URL or a number is invalid, or a chat option is given without ``--upstream-url``.
    """
    if not args.upstream_url:
        if args.memory_budget is not None or args.store_only or args.upstream_timeout is not None:
            raise ValueError(
                "--memory-budget, --store-only and --upstream-timeout need --upstream-url "
                f"(or {UPSTREAM_URL_ENV})"
            )
        return None
    options: Dict[str, Any] = {"recall": not args.store_only}
    if args.memory_budget is not None:
        options["memory_budget"] = args.memory_budget
    if args.upstream_timeout is not None:
        options["read_timeout"] = args.upstream_timeout
    key = environ.get(UPSTREAM_KEY_ENV, "").strip() or None
    return ChatUpstream(args.upstream_url, api_key=key, **options)


def search_defaults(args: argparse.Namespace, program: str) -> Dict[str, Any]:
    """``--fill`` and ``--min-relevance`` as :class:`~llmslim.memory.Memory` options; a pair it refuses ends the
    command with a one-line error."""
    floor = args.min_relevance
    if floor is not None and not 0 <= floor <= 1:
        raise SystemExit(f"{program}: --min-relevance must be a number from 0 to 1")
    if args.fill and floor is not None:
        raise SystemExit(f"{program}: --fill and --min-relevance cannot be combined")
    return {"fill": args.fill, "min_relevance": floor}


def add_screen_argument(parser: argparse.ArgumentParser) -> None:
    """``--screen`` for a command that writes to memory (``llmslim serve``, ``llmslim mcp``, ``llmslim import``)."""
    parser.add_argument(
        "--screen",
        choices=tuple(SCREENS),
        default=None,
        help="What is masked before a message is stored (env LLMSLIM_SCREEN). default: credentials and card numbers "
        "(API keys, tokens, private keys, passwords and PINs after their label, one-time codes) become "
        "[REDACTED:<kind>]. personal: also national and tax ids, bank codes and account numbers, payment handles. "
        "all: also any run of nine or more digits. off: store text as given. Pattern matching, so a safety net and "
        "not a guarantee.",
    )


def screen_from(name: Optional[str], environ: Mapping[str, str] = os.environ) -> ScreenOption:
    """The screen ``--screen`` names, else the one ``LLMSLIM_SCREEN`` names, else the default one.

    Raises:
        ValueError: ``LLMSLIM_SCREEN`` is not one of the names.
    """
    chosen = name or environ.get("LLMSLIM_SCREEN", "").strip().lower() or "default"
    if chosen not in SCREENS:
        raise ValueError(f"LLMSLIM_SCREEN must be one of {', '.join(SCREENS)}, not {chosen!r}")
    return SCREENS[chosen]


def open_memory(
    db: str,
    *,
    budget: int,
    program: str,
    model: Optional[str] = None,
    screen: ScreenOption = True,
    **options: Any,
) -> Memory:
    """The memory at ``--db`` for a command that serves it. A store that can't be opened (the database is down, the
    credentials are wrong, its extra is not installed) ends the command with a one-line error instead of a traceback,
    with the URL's password and secret options removed. ``model`` (``--model``) names the model whose tokens budgets
    are counted in; ``None`` for the default count. ``options`` are further options of
    :class:`~llmslim.memory.Memory` (``search_defaults``)."""
    try:
        return Memory(
            storage_target(db),
            budget=budget,
            token_counter=model or None,
            screen=screen,
            **options,
        )
    except Exception as error:
        message = f"{type(error).__name__}: {error}"
        if "://" in db:
            message = _scrub(message, _url_secrets(db))
        raise SystemExit(f"{program}: could not open the memory store: {message}") from None


def allowed_hosts_from(
    values: Sequence[str], environ: Mapping[str, str] = os.environ
) -> Optional[List[str]]:
    """Host names from ``--allowed-host`` flags, else from ``LLMSLIM_ALLOWED_HOSTS``; ``None`` when neither is set."""
    raw = list(values) or environ.get("LLMSLIM_ALLOWED_HOSTS", "").split(",")
    hosts = [host.strip() for host in raw if host.strip()]
    return hosts or None


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    if args.new_key:
        import secrets

        print(secrets.token_urlsafe(32))
        return 0
    if args.budget <= 0:
        raise SystemExit("--budget must be a positive number of tokens")
    defaults = search_defaults(args, "llmslim serve")
    try:
        keys = api_keys_from(args.api_key)
        chat = chat_upstream_from(args)
        screen = screen_from(args.screen)
    except ValueError as error:
        raise SystemExit(str(error)) from error
    if not keys and not is_loopback(args.host):
        raise SystemExit(
            f"refusing to serve on {args.host} without an API key: set LLMSLIM_API_KEYS or pass --api-key "
            "(make one with: llmslim serve --new-key)"
        )
    try:
        import uvicorn
    except ImportError as error:  # pragma: no cover - exercised only without the extra
        raise _missing_server_extra() from error
    app = create_app(
        open_memory(
            args.db,
            budget=args.budget,
            program="llmslim serve",
            model=args.model,
            screen=screen,
            **defaults,
        ),
        api_keys=keys,
        allowed_hosts=allowed_hosts_from(args.allowed_host),
        chat=chat,
    )
    if not keys:
        logger.warning("no API key set: serving %s:%s without authentication", args.host, args.port)
    if chat is not None:
        upstream = urlsplit(chat.base)
        logger.warning(
            "chat endpoint on (experimental): POST /v1/chat/completions forwards to %s://%s%s, %s",
            upstream.scheme,
            upstream.netloc,
            upstream.path,
            "with an upstream key"
            if chat.api_key
            else f"with no upstream key ({UPSTREAM_KEY_ENV} unset)",
        )
        if chat.api_key and upstream.scheme == "http" and not is_loopback(upstream.hostname or ""):
            logger.warning(
                "the upstream key goes over plain HTTP to %s; use https:// outside a private network",
                upstream.hostname,
            )
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


__all__ = ["ChatUpstream", "create_app", "main"]

if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
