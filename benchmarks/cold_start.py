"""Cold start: what the first call in a new process costs, next to what the same call costs once it is warm.

Every run starts a new Python process, so nothing is loaded in it, and measures there:

- ``import llmslim`` (wall time), and the process's resident memory after it;
- the first call of one function, including every import that call triggers, and the memory after it;
- the same call again, five times (the median is the warm time);
- whether scikit-learn or SciPy got imported along the way.

One function is measured per process, so each "first call" really is the first. The README's cold-start table is
this script's output::

    python -m benchmarks.cold_start                      # this checkout, 10 runs of each scenario
    python -m benchmarks.cold_start --runs 20 --no-tiktoken
    python -m benchmarks.cold_start --compare ../llmslim-0.12.0   # another checkout, run alternately with this one
    python -m benchmarks.cold_start --json cold_start.json

``--no-tiktoken`` hides tiktoken from the child processes, which is what ``pip install llmslim`` without extras
gives (tokens are then estimated). With tiktoken installed, the first call also loads its encoding from disk.
``--compare`` runs another checkout with the same interpreter and the same installed packages, one run of each in
turn, so that a busy machine slows both alike. Nothing here calls a model or the network.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]

SCENARIOS = (
    "import only",
    "compress",
    "compress with a query",
    "fit_text",
    "shorten_tool_output",
    "warmup",
)

# Runs in the child process: argv is the checkout, the scenario and "1" to hide tiktoken.
CHILD = r"""
import json, os, sys, time

root, scenario, no_tiktoken = sys.argv[1], sys.argv[2], sys.argv[3] == "1"
sys.path.insert(0, root)
if no_tiktoken:
    sys.modules["tiktoken"] = None  # "import tiktoken" now raises ImportError, as when it is not installed


def rss_mb():
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
                (name, ctypes.c_size_t)
                for name in (
                    "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
                    "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage",
                )
            ]

        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        if not kernel32.K32GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
            return None
        return counters.WorkingSetSize / 1e6
    try:
        with open("/proc/self/statm") as statm:
            return int(statm.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1e6
    except OSError:
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss  # the peak: all macOS offers without psutil
        return peak / 1e6 if sys.platform == "darwin" else peak / 1e3


started = time.perf_counter()
import llmslim

import_ms = (time.perf_counter() - started) * 1000
rss_import = rss_mb()

prose = " ".join(
    f"Service {i} answered in {40 + i * 7 % 900} ms after its cache was moved to region {i % 5}, "
    f"and the on-call engineer wrote that down in ticket {1000 + i}."
    for i in range(160)
)
log = "\n".join(
    f"2026-11-20T10:{i // 60 % 60:02d}:{i % 60:02d} {'ERROR upstream timeout' if i % 397 == 0 else 'INFO ok'} "
    f"request {i} took {i * 37 % 800} ms"
    for i in range(1500)
)


def call():
    if scenario == "compress":
        return llmslim.compress(prose, target_ratio=0.5)
    if scenario == "compress with a query":
        return llmslim.compress(prose, target_ratio=0.5, query="Which service was slow in region 3?")
    if scenario == "fit_text":
        from llmslim._fit import fit_text  # the private path: it exists before the name became public too

        return fit_text(log, 2000, "Which requests timed out?")
    if scenario == "shorten_tool_output":
        from llmslim._tool_output import shorten_tool_output

        return shorten_tool_output(log, "Which requests timed out?")
    if scenario == "warmup":
        return llmslim.warmup()
    return None


started = time.perf_counter()
call()
first_ms = (time.perf_counter() - started) * 1000
rss_first = rss_mb()
after_warmup_ms = None
if scenario == "warmup":  # then a first real call, which the warm-up has paid for
    scenario = "fit_text"
    started = time.perf_counter()
    call()
    after_warmup_ms = (time.perf_counter() - started) * 1000
    scenario = "warmup"
warm = []
for _ in range(5):
    started = time.perf_counter()
    call()
    warm.append((time.perf_counter() - started) * 1000)
warm.sort()
print(json.dumps({
    "import_ms": import_ms,
    "first_ms": first_ms,
    "warm_ms": warm[2],
    "after_warmup_ms": after_warmup_ms,
    "rss_import_mb": rss_import,
    "rss_first_mb": rss_first,
    "heavy": sorted(m for m in ("sklearn", "scipy") if m in sys.modules),
    "counter": llmslim.tokens.get_active_token_counter_name() if scenario != "import only" else None,
    "version": llmslim.__version__,
}))
"""


def run_once(root: Path, scenario: str, no_tiktoken: bool) -> Dict[str, Any]:
    """One measurement of ``scenario`` in a new process that imports the checkout at ``root``."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONSTARTUP")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"  # so a run never changes what the next one finds on disk
    done = subprocess.run(
        [sys.executable, "-c", CHILD, str(root), scenario, "1" if no_tiktoken else "0"],
        capture_output=True,
        text=True,
        check=True,
        cwd=str(root),
        env=env,
    )
    return json.loads(done.stdout.strip().splitlines()[-1])


def has_warmup(root: Path) -> bool:
    return (root / "llmslim" / "_warmup.py").exists()


def measure(
    roots: Dict[str, Path], runs: int, no_tiktoken: bool, scenarios: Sequence[str] = SCENARIOS
) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
    """``{label: {scenario: [one result per run]}}``, the checkouts and scenarios taken in turn on every run."""
    results: Dict[str, Dict[str, List[Dict[str, Any]]]] = {label: {} for label in roots}
    for (
        root
    ) in roots.values():  # one discarded run each, so the operating system has the files cached
        run_once(root, "compress", no_tiktoken)
    for _ in range(runs):
        for scenario in scenarios:
            for label, root in roots.items():
                if scenario == "warmup" and not has_warmup(root):
                    continue
                results[label].setdefault(scenario, []).append(
                    run_once(root, scenario, no_tiktoken)
                )
    return results


def spread(values: Sequence[Optional[float]], digits: int = 0) -> str:
    """``median (min to max)`` of the values that were measured."""
    numbers = [value for value in values if value is not None]
    if not numbers:
        return "n/a"
    middle, low, high = statistics.median(numbers), min(numbers), max(numbers)
    return f"{middle:,.{digits}f} ({low:,.{digits}f} to {high:,.{digits}f})"


def table(results: Dict[str, Dict[str, List[Dict[str, Any]]]]) -> str:
    """The measurements as a Markdown table: median (min to max) per checkout and scenario."""
    lines = [
        "| Checkout | Scenario | `import llmslim` ms | First call ms | Warm call ms | RSS after import MB | "
        "RSS after first call MB | scikit-learn loaded |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for label, by_scenario in results.items():
        for scenario, runs in by_scenario.items():
            first = "n/a" if scenario == "import only" else spread([r["first_ms"] for r in runs])
            warm = "n/a" if scenario == "import only" else spread([r["warm_ms"] for r in runs], 1)
            if scenario == "warmup":
                warm = "first fit_text after it: " + spread([r["after_warmup_ms"] for r in runs], 1)
            lines.append(
                f"| {label} | {scenario} | {spread([r['import_ms'] for r in runs])} | {first} | {warm} | "
                f"{spread([r['rss_import_mb'] for r in runs])} | {spread([r['rss_first_mb'] for r in runs])} | "
                f"{'yes' if any(r['heavy'] for r in runs) else 'no'} |"
            )
    return "\n".join(lines)


def machine() -> str:
    """The machine and interpreter, for the line under the table."""
    parts = [
        platform.platform(),
        platform.processor() or platform.machine(),
        f"{os.cpu_count()} logical CPUs",
        f"Python {platform.python_version()}",
    ]
    return ", ".join(parts)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument(
        "--runs", type=int, default=10, help="new processes per scenario (default 10)"
    )
    parser.add_argument(
        "--compare", type=Path, help="another llmslim checkout to run alternately with this one"
    )
    parser.add_argument(
        "--no-tiktoken", action="store_true", help="hide tiktoken, as in an install without extras"
    )
    parser.add_argument("--json", type=Path, help="also write every run's numbers to this file")
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be at least 1")

    roots = {"this checkout": ROOT}
    if args.compare is not None:
        other = args.compare.resolve()
        if not (other / "llmslim" / "__init__.py").exists():
            parser.error(f"{other} is not an llmslim checkout")
        roots = {f"other ({other.name})": other, **roots}
    results = measure(roots, args.runs, args.no_tiktoken)
    counters = {
        r["counter"] for runs in results["this checkout"].values() for r in runs if r["counter"]
    }
    print(table(results))
    print()
    print(
        f"Median (min to max) of {args.runs} new processes per row. Token counter: {', '.join(sorted(counters))}. "
        f"{machine()}."
    )
    if args.json is not None:
        document = {
            "machine": machine(),
            "runs": args.runs,
            "no_tiktoken": args.no_tiktoken,
            "results": results,
        }
        args.json.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
