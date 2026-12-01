"""Command-line interface for llmslim.

Usage:
    llmslim input.txt -r 0.5 -o compressed.txt --stats
    llmslim input.txt --detect --mode quality
    llmslim input.txt --analyze
    cat prompt.txt | llmslim --ratio 0.4 --cost gpt-5
    llmslim mcp --db memory.db          # memory and context tools for MCP clients
    llmslim serve --db memory.db        # the same over HTTP, for apps in any language
    llmslim wrap claude                 # run Claude Code with long tool output compressed, cache-safe
    llmslim import claude-code          # bring Claude Code history (or chatgpt, claude-ai, mem0, jsonl) into memory

``llmslim --help`` lists every command (``COMMANDS``); ``llmslim <command> --help`` shows its options.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Sequence, Tuple

from .analysis import analyze as run_analysis
from .core import compress
from .cost import estimate_cost_savings, list_supported_models
from .memory._import_types import FORMATS
from .modes import list_modes
from .planning import PolicyPreset, plan_context
from .runtime import ContextRuntime
from .tokens import count_tokens
from .tools import canonical_json, fingerprint_tool_schema, from_mcp_tool, inspect_schema


def _commands_help() -> str:
    """The command list ``llmslim --help`` ends with: each command of :data:`COMMANDS` and its line."""
    width = max(len(name) for name, _, _ in COMMANDS)
    lines = [f"  {name:<{width}}  {line}" for name, line, _ in COMMANDS]
    return "\n".join(
        ["commands:", *lines, "", "Run 'llmslim <command> --help' for a command's options."]
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="llmslim",
        usage="%(prog)s [options] [input]\n       %(prog)s <command> [options]",
        # Laid out by hand, within 80 columns: the formatter keeps the epilog's command list as it is.
        description=(
            "Compress text and prompts to fit an LLM token budget while preserving\n"
            "instructions and entities. With a command (below), serve memory, import\n"
            "history, run the proxy or plan a context."
        ),
        epilog=_commands_help(),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "input",
        nargs="?",
        help="Path to an input text file. Reads from stdin if omitted.",
    )
    parser.add_argument(
        "-r",
        "--ratio",
        type=float,
        default=0.5,
        help="Target fraction of tokens to keep, e.g. 0.5 = 50%% reduction (default: 0.5).",
    )
    parser.add_argument(
        "-m",
        "--mode",
        type=str,
        default=None,
        help=f"Optimisation mode. Options: 'auto', {', '.join(list_modes())}",
    )
    parser.add_argument(
        "--detect",
        action="store_true",
        help="Auto-detect input content type and populate detailed telemetry.",
    )
    parser.add_argument(
        "--analyze",
        action="store_true",
        help="Run content analysis only and print the profile (does not perform compression).",
    )
    parser.add_argument(
        "-q",
        "--query",
        type=str,
        default=None,
        help="Optional query for relevance-aware compression (RAG use case).",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=str,
        default=None,
        help="Write compressed text to this file instead of stdout.",
    )
    parser.add_argument(
        "--stats",
        action="store_true",
        help="Print compression statistics to stderr.",
    )
    parser.add_argument(
        "--cost",
        type=str,
        default=None,
        metavar="MODEL",
        help=f"Print a cost-savings estimate for MODEL. Options: {', '.join(list_supported_models())}",
    )
    parser.add_argument(
        "-s",
        "--strategy",
        type=str,
        default="extractive",
        choices=["extractive", "rewrite", "hybrid"],
        help="Optimization strategy: 'extractive' (default), 'rewrite', or 'hybrid'.",
    )
    parser.add_argument(
        "-b",
        "--backend",
        type=str,
        default="tfidf",
        help="Embedding backend for semantic ranking: 'tfidf' (fast, default) or 'semantic'/'sentence-transformers'.",
    )
    parser.add_argument(
        "--requests-per-day",
        type=int,
        default=1000,
        help="Request volume used for --cost estimates (default: 1000).",
    )
    return parser


def build_tools_parser() -> argparse.ArgumentParser:
    """Build the offline tool-catalog inspection parser.

    This intentionally accepts a local JSON file only. MCP endpoints and
    credentials belong in explicit host application configuration rather than
    command-line history.
    """
    parser = argparse.ArgumentParser(
        prog="llmslim tools",
        description="Inspect or measure a local MCP-compatible tool catalog JSON file.",
    )
    subparsers = parser.add_subparsers(dest="tools_command", required=True)
    for name, help_text in (
        ("inspect", "Inspect tool identities, schema bounds, and fingerprints."),
        ("measure", "Measure the complete authoritative tool catalog context cost."),
    ):
        command = subparsers.add_parser(name, help=help_text)
        command.add_argument(
            "file", help="JSON array of MCP tools, or an object containing a tools array."
        )
        command.add_argument("--json", action="store_true", help="Emit stable JSON for automation.")
    return parser


def build_plan_parser() -> argparse.ArgumentParser:
    """Build the local, provider-free adaptive context planning parser."""

    parser = argparse.ArgumentParser(
        prog="llmslim plan",
        description="Plan messages, RAG, memory, and tool schemas against a model budget.",
    )
    parser.add_argument(
        "file",
        nargs="?",
        help="Context JSON object. Reads stdin when omitted or when FILE is '-'.",
    )
    parser.add_argument("--model", default="generic-128k", help="Planner model profile ID.")
    parser.add_argument(
        "--max-input-tokens",
        type=int,
        default=None,
        help="Explicit model-input ceiling. Required for unknown model IDs.",
    )
    parser.add_argument(
        "--reserve-output-tokens",
        type=int,
        default=4096,
        help="Context-window tokens reserved for generation (default: 4096).",
    )
    parser.add_argument(
        "--safety-margin-tokens",
        type=int,
        default=256,
        help="Additional estimated-token safety margin (default: 256).",
    )
    parser.add_argument(
        "--policy",
        choices=[policy.value for policy in PolicyPreset],
        default=PolicyPreset.BALANCED.value,
    )
    parser.add_argument("--query", default=None, help="Override the JSON relevance query.")
    parser.add_argument("--json", action="store_true", help="Emit the complete stable JSON plan.")
    parser.add_argument(
        "--no-content",
        action="store_true",
        help="Omit context bodies from JSON output for safer diagnostics.",
    )
    parser.add_argument("-o", "--output", help="Write output to this file instead of stdout.")
    parser.add_argument(
        "--fail-on-infeasible",
        action="store_true",
        help="Return exit code 3 when mandatory context exceeds the budget.",
    )
    return parser


def build_context_parser() -> argparse.ArgumentParser:
    """Build the provider-free Context Inspector command parser."""
    parser = argparse.ArgumentParser(
        prog="llmslim context",
        description="Inspect and plan one local agent context envelope.",
    )
    parser.add_argument("command", choices=("inspect", "plan", "trace", "graph"))
    parser.add_argument("file", help="Context JSON object or '-' for standard input.")
    parser.add_argument("--model", default="generic-128k")
    parser.add_argument("--max-input-tokens", type=int, default=None)
    parser.add_argument("--quality-floor", type=float, default=0.80)
    parser.add_argument(
        "--objective",
        choices=("balanced", "quality", "cost", "latency", "minimize_tokens"),
        default="balanced",
    )
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    parser.add_argument(
        "--include-content", action="store_true", help="Include prompt bodies in local output."
    )
    parser.add_argument("--fail-on-infeasible", action="store_true")
    return parser


IMPORT_FORMATS = ("auto", *FORMATS)


def build_import_parser() -> argparse.ArgumentParser:
    """Build the ``llmslim import`` parser: chat history from other tools into LLMSlim memory."""
    from .mcp_server import DEFAULT_DB
    from .server import add_screen_argument

    parser = argparse.ArgumentParser(
        prog="llmslim import",
        description=(
            "Import chat history into LLMSlim memory, verbatim and with no model call: Claude Code transcripts, "
            "ChatGPT and Claude.ai data exports, Mem0 exports or generic JSONL. Importing again adds only what "
            "is new. Thinking is never imported, tool output only with --include-tool-output, and obvious "
            "credentials and card numbers are redacted first (--screen). See docs/IMPORT.md."
        ),
    )
    parser.add_argument(
        "format",
        choices=IMPORT_FORMATS,
        help="The format of PATH; 'auto' tells them apart from what the file holds.",
    )
    parser.add_argument(
        "path",
        nargs="?",
        help=(
            "File or folder to import: a .jsonl transcript, a project folder or ~/.claude for claude-code "
            "(the default); the export zip, its folder or conversations.json for chatgpt and claude-ai; "
            "a JSON or JSONL file for mem0 and jsonl."
        ),
    )
    parser.add_argument(
        "--db",
        default=os.environ.get("LLMSLIM_MEMORY_DB") or str(DEFAULT_DB),
        help=f"SQLite file, postgresql:// or mongodb:// URL to import into (env LLMSLIM_MEMORY_DB; default {DEFAULT_DB}).",
    )
    parser.add_argument(
        "--user-id",
        default=os.environ.get("LLMSLIM_USER_ID") or None,
        help=(
            "Store every turn under this user (env LLMSLIM_USER_ID). Otherwise a record's own user_id "
            '(mem0, jsonl) is kept, else "default", the user llmslim mcp serves by default.'
        ),
    )
    parser.add_argument(
        "--agent-id",
        default=os.environ.get("LLMSLIM_AGENT_ID") or None,
        help="Store every turn under this agent (env LLMSLIM_AGENT_ID).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Read and count everything, store nothing (a SQLite file is opened read-only).",
    )
    parser.add_argument(
        "--since",
        default=None,
        help="Only turns at or after this time (ISO-8601, e.g. 2025-01-31).",
    )
    parser.add_argument("--until", default=None, help="Only turns before this time (ISO-8601).")
    parser.add_argument(
        "--limit", type=int, default=None, help="Stop after importing this many new turns."
    )
    parser.add_argument(
        "--include-tool-output",
        action="store_true",
        help="Also import tool calls and results (off by default: tool output is where secrets usually are).",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Stop at the first malformed or oversized record instead of skipping and counting it.",
    )
    add_screen_argument(parser)
    parser.add_argument(
        "--no-redact",
        action="store_true",
        help="Store text as it is, without replacing API keys, tokens, passwords and card numbers. The same as "
        "--screen off.",
    )
    parser.add_argument("--json", action="store_true", help="Print the report as JSON on stdout.")
    return parser


def _import_summary(report: Any, target: str) -> str:
    from .memory._import_types import FORMAT_NAMES

    users = sorted({session.user_id for session in report.sessions})
    verb = "Would import" if report.dry_run else "Imported"
    lines = [
        f"{verb} {FORMAT_NAMES.get(report.format, report.format)} history from {report.source}",
        f"  into:        {target}" + (f" (user {', '.join(users)})" if users else ""),
        f"  files:       {report.files}",
        f"  sessions:    {len(report.sessions)}",
        f"  turns:       {report.imported} {'to import' if report.dry_run else 'imported'}, "
        f"{report.duplicates} already there, {report.skipped_total} skipped",
    ]
    if report.skipped:
        lines.append(
            "  skipped:     " + ", ".join(f"{reason} {n}" for reason, n in report.skipped.items())
        )
    if report.malformed:
        lines.append(f"  malformed:   {report.malformed} (not valid JSON, or not in the format)")
    if report.redactions:
        total = sum(report.redactions.values())
        kinds = ", ".join(f"{kind} {n}" for kind, n in report.redactions.items())
        lines.append(f"  redacted:    {total} value{'s' if total != 1 else ''} ({kinds})")
    if report.limited:
        lines.append("  stopped at --limit; run it again to import the rest")
    for error in report.errors:
        lines.append(f"  error:       {error}")
    if report.dry_run:
        lines.append("  dry run: nothing was stored")
    return "\n".join(lines)


def _emit(text: str, stream: Any) -> None:
    """Print ``text``, replacing what the stream's encoding can't show (a title in another script, printed to a
    Windows console or a redirected file), instead of failing on it."""
    try:
        print(text, file=stream)
    except UnicodeEncodeError:
        encoding = getattr(stream, "encoding", None) or "utf-8"
        print(text.encode(encoding, "replace").decode(encoding), file=stream)


def _run_import_command(argv: Sequence[str]) -> int:
    from .memory import HistoryImportError, import_history
    from .memory._import_sources import default_claude_dir
    from .memory.mongo import is_mongodb_url
    from .memory.postgres import is_postgres_url
    from .server import screen_from

    parser = build_import_parser()
    args = parser.parse_args(argv)
    if args.path is None:
        if args.format != "claude-code":
            parser.error(f"name the file or folder to import for {args.format}")
        args.path = str(default_claude_dir())
    if args.no_redact and args.screen not in (None, "off"):
        parser.error(
            f"--no-redact stores text as it is; it can't be combined with --screen {args.screen}"
        )
    try:
        screen = False if args.no_redact else screen_from(args.screen)
    except ValueError as exc:
        parser.error(str(exc))
    if is_postgres_url(args.db) or is_mongodb_url(args.db):
        target = args.db
        # The URL may hold a password, so it is never printed.
        display = "a Postgres database" if is_postgres_url(args.db) else "a MongoDB database"
    else:
        target = str(Path(args.db).expanduser())
        display = target

    def progress(session: Any) -> None:
        title = f" {session.title!r}" if session.title else ""
        _emit(
            f"  {session.session_id}{title}: {session.turns} turns, {session.imported} new, "
            f"{session.duplicates} already there",
            sys.stderr,
        )

    try:
        report = import_history(
            args.path,
            target,
            format=args.format,
            user_id=args.user_id,
            agent_id=args.agent_id,
            since=args.since,
            until=args.until,
            limit=args.limit,
            include_tool_output=args.include_tool_output,
            dry_run=args.dry_run,
            strict=args.strict,
            redact=screen,
            on_session=None if args.json else progress,
        )
    except (ValueError, TypeError) as exc:
        if not isinstance(exc, HistoryImportError):
            parser.error(str(exc))
        _emit(f"llmslim import: error: {exc}", sys.stderr)
        return 1
    except (
        Exception
    ) as exc:  # the store could not be opened or written: a fatal error, not a traceback
        _emit(f"llmslim import: error: {type(exc).__name__}: {exc}", sys.stderr)
        return 1
    if args.json:
        _emit(json.dumps(report.to_dict(), ensure_ascii=False, sort_keys=True), sys.stdout)
    else:
        _emit(_import_summary(report, display), sys.stdout)
    return 0 if report.ok else 1


def _load_tool_catalog(path: str) -> List[Dict[str, Any]]:
    try:
        with open(path, encoding="utf-8") as handle:
            value = json.load(handle)
    except (OSError, ValueError) as exc:
        raise ValueError("could not read a JSON tool catalog: %s" % exc) from exc
    if isinstance(value, dict):
        value = value.get("tools")
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise ValueError(
            "catalog must be a JSON array of tools or an object containing a tools array"
        )
    return value


def _tool_catalog_report(path: str) -> Dict[str, Any]:
    raw_tools = _load_tool_catalog(path)
    tools = tuple(from_mcp_tool(raw, namespace="cli") for raw in raw_tools)
    if len({tool.tool_id for tool in tools}) != len(tools):
        raise ValueError("catalog contains duplicate stable tool identities")
    details = []
    for tool in tools:
        schema = tool.input_schema or {}
        inspection = inspect_schema(schema) if schema else None
        details.append(
            {
                "tool_id": tool.tool_id,
                "name": tool.name,
                "fingerprint": fingerprint_tool_schema(tool),
                "input_schema_depth": inspection.depth if inspection is not None else 0,
                "input_schema_nodes": inspection.nodes if inspection is not None else 0,
                "external_references": list(inspection.external_references) if inspection else [],
            }
        )
    return {
        "tool_count": len(tools),
        "catalog_fingerprint": fingerprint_tool_schema({"tools": [tool.raw for tool in tools]}),
        "catalog_tokens": count_tokens(canonical_json([tool.raw for tool in tools])),
        "tools": details,
    }


def _run_tools_command(argv: Sequence[str]) -> int:
    parser = build_tools_parser()
    args = parser.parse_args(argv)
    try:
        report = _tool_catalog_report(args.file)
    except ValueError as exc:
        parser.error(str(exc))
        return 2  # argparse exits; keeps the return type explicit for callers.
    if args.json:
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        return 0
    print("Tool catalog: %s tools" % report["tool_count"])
    print("Fingerprint: %s" % report["catalog_fingerprint"])
    print("Context tokens: %s" % report["catalog_tokens"])
    if args.tools_command == "inspect":
        for tool in report["tools"]:
            print("- %(tool_id)s (%(input_schema_nodes)s schema nodes)" % tool)
    return 0


def _load_context_payload(path: str | None) -> Dict[str, Any]:
    try:
        if path and path != "-":
            with open(path, encoding="utf-8") as handle:
                raw = handle.read(20_000_001)
        else:
            raw = sys.stdin.read(20_000_001)
    except OSError as exc:
        raise ValueError("could not read context JSON: %s" % exc) from exc
    if len(raw) > 20_000_000:
        raise ValueError("context JSON exceeds the 20 MB CLI safety limit")
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("context input must be valid JSON: %s" % exc) from exc
    if not isinstance(payload, dict):
        raise ValueError("context input must be a JSON object")
    for key in ("messages", "documents", "tools", "memories", "tool_results"):
        value = payload.get(key, [])
        if not isinstance(value, list):
            raise ValueError(f"context field '{key}' must be an array")
    if payload.get("query") is not None and not isinstance(payload["query"], str):
        raise ValueError("context field 'query' must be a string")
    return payload


def _run_context_command(argv: Sequence[str]) -> int:
    parser = build_context_parser()
    args = parser.parse_args(argv)
    try:
        payload = _load_context_payload(args.file)
        runtime = ContextRuntime(
            model=args.model,
            max_input_tokens=args.max_input_tokens,
            quality_floor=args.quality_floor,
            objective=args.objective,
        )
        prepared = runtime.prepare_sync(
            session_id=payload.get("session_id"),
            user_input=payload.get("query", ""),
            messages=payload.get("messages", []),
            documents=payload.get("documents", []),
            memories=payload.get("memories", []),
            tool_results=payload.get("tool_results", []),
            tools=payload.get("tools", []),
        )
    except (TypeError, ValueError) as exc:
        parser.error(str(exc))
        return 2
    if args.command == "inspect":
        output = prepared.envelope.to_dict(include_content=args.include_content)
    elif args.command == "plan":
        output = prepared.plan.to_dict(include_content=args.include_content)
        output["quality"] = prepared.quality.to_dict()
    elif args.command == "trace":
        output = prepared.trace.to_dict()
    else:
        output = prepared.graph.to_dict()
    if args.json:
        print(json.dumps(output, ensure_ascii=False, sort_keys=True))
    else:
        print(json.dumps(output, ensure_ascii=False, sort_keys=True, indent=2))
    if args.fail_on_infeasible and not prepared.feasible:
        return 3
    return 0


def _human_plan_report(plan: Any) -> str:
    metrics = plan.metrics
    lines = [
        f"Plan status: {plan.status.value.upper()}",
        f"Model: {plan.model_profile.model_id}",
        f"Policy: {metrics.policy}",
        f"Estimated tokens: {metrics.original_tokens} -> {metrics.planned_tokens}",
        f"Budget utilization: {metrics.planned_tokens}/{metrics.budget_tokens} ({metrics.utilization:.1%})",
    ]
    if metrics.estimated_input_cost_before is not None:
        lines.append(
            "Estimated input cost: "
            f"{metrics.cost_currency} {metrics.estimated_input_cost_before:.6f} -> "
            f"{metrics.cost_currency} {metrics.estimated_input_cost_after:.6f}"
        )
    lines.extend(("", "Decisions:"))
    for decision in plan.decisions:
        lines.append(
            f"- {decision.item.item_id}: {decision.selected.method.value.upper()} "
            f"({decision.item.token_count} -> {decision.selected.token_cost} tokens) — "
            f"{decision.reason}"
        )
    if plan.warnings:
        lines.extend(("", "Warnings:"))
        lines.extend(f"- {warning}" for warning in plan.warnings)
    return "\n".join(lines)


def _run_plan_command(argv: Sequence[str]) -> int:
    parser = build_plan_parser()
    args = parser.parse_args(argv)
    try:
        payload = _load_context_payload(args.file)
        plan = plan_context(
            messages=payload.get("messages", []),
            documents=payload.get("documents", []),
            tools=payload.get("tools", []),
            memories=payload.get("memories", []),
            query=args.query if args.query is not None else payload.get("query", ""),
            model=args.model,
            max_input_tokens=args.max_input_tokens,
            reserve_output_tokens=args.reserve_output_tokens,
            safety_margin_tokens=args.safety_margin_tokens,
            policy=args.policy,
        )
    except (TypeError, ValueError) as exc:
        parser.error(str(exc))
        return 2
    output = (
        json.dumps(
            plan.to_dict(include_content=not args.no_content),
            ensure_ascii=False,
            sort_keys=True,
        )
        if args.json
        else _human_plan_report(plan)
    )
    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(output + "\n")
    else:
        print(output)
    if args.fail_on_infeasible and not plan.feasible:
        return 3
    return 0


def _run_serve_command(argv: Sequence[str]) -> int:
    from .server import main as run_server

    return run_server(argv)


def _run_mcp_command(argv: Sequence[str]) -> int:
    from .mcp_server import main as run_mcp_server

    return run_mcp_server(argv)


def _run_proxy_command(argv: Sequence[str]) -> int:
    from .proxy.cli import main as run_proxy

    return run_proxy(argv)


def _run_wrap_command(argv: Sequence[str]) -> int:
    from .proxy.cli import wrap

    return wrap(argv)


#: The ``llmslim`` commands, in the order ``llmslim --help`` lists them: (name, its line in the help, runner).
#: ``main`` dispatches on these names, so a command can't be added without a line in the help. Any other first
#: argument is the input file of the default command, which compresses text.
COMMANDS: Tuple[Tuple[str, str, Callable[[Sequence[str]], int]], ...] = (
    (
        "serve",
        "Serve memory and context fitting over HTTP, for apps in any language.",
        _run_serve_command,
    ),
    ("mcp", "Serve memory and context tools to MCP clients (stdio or HTTP).", _run_mcp_command),
    (
        "import",
        "Import chat history (Claude Code, ChatGPT, Claude.ai, Mem0, JSONL).",
        _run_import_command,
    ),
    (
        "proxy",
        "Run a proxy that compresses tool output, cache-safe (experimental).",
        _run_proxy_command,
    ),
    ("wrap", "Run a coding agent (claude) through that proxy (experimental).", _run_wrap_command),
    ("plan", "Plan messages, RAG, memory and tools against a model budget.", _run_plan_command),
    ("context", "Inspect and plan one agent context envelope.", _run_context_command),
    ("tools", "Inspect or measure a local MCP tool catalog file.", _run_tools_command),
)


def main(argv=None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    for name, _, run in COMMANDS:
        if arguments[:1] == [name]:
            return run(arguments[1:])
    parser = build_parser()
    args = parser.parse_args(arguments)

    if args.input:
        with open(args.input, encoding="utf-8") as f:
            text = f.read()
    else:
        text = sys.stdin.read()

    if args.analyze:
        profile = run_analysis(text)
        print("--- Content Analysis Profile ---")
        print(f"Content Type     : {profile.content_type.value}")
        print(f"Confidence       : {profile.confidence:.0%}")
        print(f"Secondary Types  : {', '.join(s.value for s in profile.secondary_types) or 'None'}")
        print(f"Has Structure    : {profile.has_structure}")
        print(f"Estimated Tokens : {profile.estimated_tokens}")
        print(f"Language Hint    : {profile.language_hint or 'None'}")
        print(f"Structure Depth  : {profile.structure_depth}")
        print(f"Instruction Dens.: {profile.instruction_density:.2f}")
        print(f"Entity Density   : {profile.entity_density:.2f}")
        return 0

    result = compress(
        text,
        target_ratio=args.ratio,
        query=args.query,
        mode=args.mode,
        detect_content=args.detect,
        strategy=args.strategy,
        embedding_backend=args.backend,
    )

    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(result.compressed_text)
    else:
        print(result.compressed_text)

    if args.stats:
        print("\n--- Compression Stats ---", file=sys.stderr)
        if result.mode is not None or result.content_type is not None:
            print(result.detailed_summary(), file=sys.stderr)
        else:
            print(result.summary(), file=sys.stderr)

    if args.cost:
        print("\n--- Cost Savings Estimate ---", file=sys.stderr)
        estimate = estimate_cost_savings(
            result.original_tokens,
            result.compressed_tokens,
            model=args.cost,
            requests_per_day=args.requests_per_day,
        )
        print(estimate.summary(), file=sys.stderr)

    return 0


if __name__ == "__main__":
    sys.exit(main())
