#!/usr/bin/env python3
"""Read-only measurement of the client-execution load of a running server.

Measures, over one window of N seconds, what the server spends on work the
clients could do themselves: its CPU time, the client-execution routes
(``/play/pos``, ``/play/worldmap``, ``/play/orders``), the travel-ticker beats
and the prop-action ``advance()`` / ``_advance_run`` / ``_validate`` steps (the
``hot_path client_exec_routes`` and ``hot_path client_exec_ticker`` lines of
``logs/main.log``), the ``/play/pos`` reports per reason (``tick``, ``stop``,
``room``, ``action``, ``location`` — the ``hot_path client_exec_pos_reasons``
lines, plan E4), the motion orders published (``client_exec_orders``: per kind,
new or revision), the pushes of the topic ``orders`` and of
``sync_topics.travel_changed`` (``hot_path notify``), the route-window reads of
``/play/orders`` (``client_exec_orders_reads``) and the follower writes of a free
avatar leader's party (``client_exec_follow``, plan E7), and — with
``--client-log`` — how long the native client took for its first visible step
(``[native] first_step ...`` lines) and what its open-air avoidance costs
(``[native] open_avoid agents_max=<n> ms=<ms>``, one line per 60 s of client
time with an agent alive: the most agents on the open-air map and the summed
wall time of the avoidance sync in that interval).

It only READS: ``/proc/<pid>/stat``, ``/proc/<pid>/cmdline`` and the growth of
the two log files. No world DB, no HTTP, nothing is started or stopped.

Scenario to run while measuring (the same each time, so runs compare): the
cumulative checklist of the measurement document
(docs/superpowers/measurements/2026-11-25-client-ausfuehrung-e0-baseline.md); its
core is: the avatar walks freely for 60 s and then takes an armchair; three
NPCs go to bed one after another; an overland journey is running. Recommended window:
``--seconds 420`` (the hot_path lines come once a minute and the first one of
the window is dropped, so a window under 180 s leaves too few lines — the
script warns on stderr).

Usage:
    ./.venv/bin/python scripts/measure_client_execution.py record --seconds 420 \\
        [--pid PID] [--log logs/main.log] [--client-log <export>/logs/native-<time>.log] \\
        [--label TEXT] [--out PATH]

    ./.venv/bin/python scripts/measure_client_execution.py compare \\
        --doc <measurement md> --base "E0 baseline" --run "E7 run"

``compare`` only reads the document: per label prefix it takes the LAST section
``## <label> — <ISO time>`` whose label starts with the prefix and prints one
Markdown table ``| Metric | <base> | <run> | Δ % |`` — a metric present in only one
of the two shows ``n/a`` on the other side, Δ is n/a unless both values are
numbers and the base is not 0.

Without ``--pid`` the server PID is read from ``.pids/main.pid`` (start.sh writes
the uvicorn process there, not the ``sg`` wrapper). The PID must be the
uvicorn Python process itself. Output goes to stdout; ``--out`` additionally
appends it to a file under the heading ``## <label> — <ISO time>``.

Rates: every hot_path line holds the counts of the minute BEFORE it, so the
first line of the window counts events from before the window started — it
is dropped; the rest is summed and divided by the time between the first and
the last line (midnight wraps). A log that SHRINKS during the window (rotated
by a restart) aborts the run.
"""
from __future__ import annotations

import argparse
import os
import re
import statistics
import sys
import time
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MIN_SECONDS = 180
DAY_S = 24 * 3600

_HOT_PATH_RE = re.compile(r"^(\d\d):(\d\d):(\d\d) \[hot_path\] INFO hot_path (\S+)((?: \S+=\d+)*)\s*$")
_OPEN_AVOID_RE = re.compile(r"\[native\] open_avoid agents_max=(\d+) ms=([0-9.]+)\s*$")
_SECTION_RE = re.compile(r"^## (.+?) — (\S+)\s*$")
_LEADING_NUMBER_RE = re.compile(r"^-?\d+(?:\.\d+)?")
_FIRST_STEP_RE = re.compile(
    r"\[native\] first_step source=(\S+) (?:ms=([0-9.]+) frames=\d+|timeout)\s*$")


class LogShrunk(RuntimeError):
    """A log file is smaller now than at the start of the window (rotated)."""


def cpu_ticks(stat_text: str) -> int:
    """utime + stime (fields 14 and 15, 1-based) of a /proc/<pid>/stat text.

    The command name may contain spaces and parentheses, so the fields are
    split after the LAST ")": there field 3 (state) is index 0, so utime and
    stime are index 11 and 12."""
    tail = stat_text[stat_text.rindex(")") + 1:].split()
    return int(tail[11]) + int(tail[12])


def parse_hot_path(text: str, name: str) -> list[tuple[int, dict[str, int]]]:
    """The ``hot_path <name> k=v ...`` lines of a log text as
    (seconds of the day, {key: count}); every other line is ignored."""
    out: list[tuple[int, dict[str, int]]] = []
    for line in text.splitlines():
        mo = _HOT_PATH_RE.match(line)
        if not mo or mo.group(4) != name:
            continue
        t = int(mo.group(1)) * 3600 + int(mo.group(2)) * 60 + int(mo.group(3))
        counts: dict[str, int] = {}
        for part in mo.group(5).split():
            key, _, val = part.rpartition("=")
            counts[key] = counts.get(key, 0) + int(val)
        out.append((t, counts))
    return out


def window_rates(lines: list[tuple[int, dict[str, int]]]) -> dict | None:
    """Rates per minute over a window of hot_path lines.

    The first line is dropped (its counts belong to the minute before the
    window), the others are summed; the span is last minus first timestamp,
    wrapped at midnight. None with fewer than 2 lines."""
    if len(lines) < 2:
        return None
    span = 0
    for (t0, _), (t1, _) in zip(lines, lines[1:]):
        span += (t1 - t0) % DAY_S
    if span <= 0:
        return None
    sums: dict[str, int] = {}
    for _, counts in lines[1:]:
        for key, val in counts.items():
            sums[key] = sums.get(key, 0) + val
    rates = {key: val / span * 60.0 for key, val in sums.items()}
    return {"rates": rates, "sums": sums, "span_s": span}


def is_server_cmdline(raw: bytes) -> bool:
    """True when a /proc/<pid>/cmdline (NUL-separated) is the uvicorn Python
    process itself — not a ``sg`` or ``bash`` wrapper around it."""
    args = [a.decode("utf-8", "replace") for a in raw.split(b"\0") if a]
    if not args or not os.path.basename(args[0]).startswith("python"):
        return False
    return any(a == "uvicorn" or a.endswith("/uvicorn") for a in args[1:])


def read_growth(path, start_size) -> str:
    """What was appended to ``path`` after byte offset ``start_size``;
    raises LogShrunk when the file is smaller now."""
    size = os.path.getsize(path)
    if size < start_size:
        raise LogShrunk(f"{path} shrank from {start_size} to {size} bytes (rotated?)")
    with open(path, "rb") as f:
        f.seek(start_size)
        return f.read(size - start_size).decode("utf-8", "replace")


def first_steps(text: str) -> list[tuple[str, float | None]]:
    """(source, ms) per ``[native] first_step`` line; ms None for a timeout."""
    out: list[tuple[str, float | None]] = []
    for line in text.splitlines():
        mo = _FIRST_STEP_RE.search(line)
        if mo:
            out.append((mo.group(1), float(mo.group(2)) if mo.group(2) is not None else None))
    return out


def open_avoid(text: str) -> list[tuple[int, float]]:
    """(agents_max, ms) per ``[native] open_avoid`` line of a client log."""
    out: list[tuple[int, float]] = []
    for line in text.splitlines():
        mo = _OPEN_AVOID_RE.search(line)
        if mo:
            out.append((int(mo.group(1)), float(mo.group(2))))
    return out


def _fmt(v, digits=1) -> str:
    if v is None:
        return "n/a"
    if isinstance(v, int):
        return str(v)
    return f"{v:.{digits}f}"


def _route_cells(win: dict | None, route: str, per_second: bool = False) -> tuple:
    if win is None:
        return None, None, None
    raw = sum(v for k, v in win["sums"].items() if k.endswith(":" + route))
    rate = raw / win["span_s"] * (1.0 if per_second else 60.0)
    return rate, raw, win["span_s"]


def _key_cells(win: dict | None, key: str) -> tuple:
    if win is None:
        return None, None, None
    raw = win["sums"].get(key, 0)
    return raw / win["span_s"] * 60.0, raw, win["span_s"]


def _sum_cells(win: dict | None, keep) -> tuple:
    """Rate per minute, raw sum and span of every key ``keep(key)`` accepts."""
    if win is None:
        return None, None, None
    raw = sum(v for k, v in win["sums"].items() if keep(k))
    return raw / win["span_s"] * 60.0, raw, win["span_s"]


#: The callers of ``sync_topics.travel_changed`` (journey start, cancel, refusal
#: at the door) as ``sync_topics._caller()`` names them: the first frame outside
#: sync_topics, ``<last module part>.<function>``. Its pushes are ``notify`` keys
#: ``presence:<caller>``.
TRAVEL_CHANGED_CALLERS = ("travel_engine.start_journey", "travel_engine.cancel_journey",
                          "travel_engine._settle_arrival")


#: The reasons a ``/play/pos`` report names (``avatar_position.POS_REASONS``), one table
#: row each. Spelled out here: the script reads logs and imports no app code.
POS_REASONS = ("tick", "stop", "room", "action", "location")


def render_table(r: dict) -> str:
    """Markdown table of one measurement. ``r`` holds measure_s, cpu_s_per_min,
    cpu_s (optional), routes / ticker / pos_reasons (window_rates results or
    None) and first_steps (list or None)."""
    measure = r.get("measure_s")
    routes = r.get("routes")
    ticker = r.get("ticker")
    reasons = r.get("pos_reasons")
    rows: list[tuple[str, tuple]] = [
        ("Server CPU s/min", (r.get("cpu_s_per_min"), r.get("cpu_s"), None)),
        ("`/play/pos`/s", _route_cells(routes, "/play/pos", per_second=True)),
        ("`/play/pos`/min", _route_cells(routes, "/play/pos")),
        *((f"`/play/pos` {reason}/min", _key_cells(reasons, reason))
          for reason in POS_REASONS),
        ("`/play/worldmap`/min", _route_cells(routes, "/play/worldmap")),
        ("`/play/orders`/min", _route_cells(routes, "/play/orders")),
        ("Ticker beats/min", _key_cells(ticker, "beat")),
        ("`advance()`/min", _key_cells(ticker, "advance")),
        ("`_advance_run`/min", _key_cells(ticker, "advance_run")),
        ("`_validate` in advance/min", _key_cells(ticker, "advance_validate")),
    ]
    lines = ["| Metric | Value | Raw sum | Log line span s | Measured s |",
             "|---|---|---|---|---|"]
    for label, (value, raw, span) in rows:
        lines.append(f"| {label} | {_fmt(value)} | {_fmt(raw)} | {_fmt(span)} | {_fmt(measure)} |")
    steps = r.get("first_steps")
    if steps is None:
        step_cell = "n/a"
    else:
        done = [ms for _, ms in steps if ms is not None]
        timeouts = sum(1 for _, ms in steps if ms is None)
        median = f"{statistics.median(done):.1f} ms" if done else "n/a"
        step_cell = f"{median} (n={len(done)}, timeouts={timeouts})"
    lines.append(f"| First step median | {step_cell} | n/a | n/a | {_fmt(measure)} |")
    orders = r.get("orders")
    notify = r.get("notify")
    travel_keys = {f"presence:{c}" for c in TRAVEL_CHANGED_CALLERS}
    e7_rows: list[tuple[str, tuple]] = [
        ("Orders published/min", _sum_cells(orders, lambda k: True)),
        ("pair revisions/min", _key_cells(orders, "pair:rev")),
        ("travel orders/min", _sum_cells(orders, lambda k: k in ("travel:new", "travel:rev"))),
        ("orders pushes/min", _sum_cells(notify, lambda k: k.startswith("orders:"))),
        ("travel_changed pushes/min", _sum_cells(notify, lambda k: k in travel_keys)),
        ("`/play/orders` windows/min", _key_cells(r.get("orders_reads"), "windows")),
        ("Follower writes/min", _key_cells(r.get("follow"), "writes")),
    ]
    for label, (value, raw, span) in e7_rows:
        lines.append(f"| {label} | {_fmt(value)} | {_fmt(raw)} | {_fmt(span)} | {_fmt(measure)} |")
    avoid = r.get("open_avoid")
    if avoid is None:
        agents_max = avoid_ms = avoid_rate = None
    else:
        agents_max = max((n for n, _ in avoid), default=0)
        avoid_ms = float(sum(ms for _, ms in avoid))
        avoid_rate = avoid_ms / measure * 60.0 if measure else None
    lines.append(f"| Open-air avoidance agents (max) | {_fmt(agents_max)} | n/a | n/a | {_fmt(measure)} |")
    lines.append(f"| Open-air avoidance ms/min | {_fmt(avoid_rate)} | {_fmt(avoid_ms)} | n/a | {_fmt(measure)} |")
    return "\n".join(lines) + "\n"


def _sections(text: str) -> list[tuple[str, dict[str, str]]]:
    """(label, {metric: value cell}) per ``## <label> — <ISO>`` section of a
    measurement document, in document order; a section ends at the next ``## ``
    heading. Header and separator rows of its tables are skipped."""
    out: list[tuple[str, dict[str, str]]] = []
    current: dict[str, str] | None = None
    for line in text.splitlines():
        if line.startswith("## "):
            mo = _SECTION_RE.match(line)
            current = {} if mo else None
            if mo:
                out.append((mo.group(1).strip(), current))
            continue
        if current is None or not line.startswith("|") or line.startswith("|---"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 2 or cells[0] == "Metric":
            continue
        current[cells[0]] = cells[1]
    return out


def _last_section(sections, prefix: str) -> dict[str, str]:
    found = [rows for label, rows in sections if label.startswith(prefix)]
    if not found:
        raise KeyError(f"no section '## {prefix}… — <time>' in the document")
    return found[-1]


def _number(cell: str | None) -> float | None:
    if cell is None:
        return None
    mo = _LEADING_NUMBER_RE.match(cell)
    return float(mo.group(0)) if mo else None


def compare_doc(text: str, base: str, run: str) -> str:
    """Markdown table comparing the LAST ``base``-prefixed section of a
    measurement document with the LAST ``run``-prefixed one. Rows in base
    order, then the rows only the run has; a missing side reads n/a, Δ % is
    (run - base) / base * 100 with one decimal and a sign, n/a unless both
    cells start with a number and the base is not 0. KeyError for a prefix
    without a section."""
    sections = _sections(text)
    b_rows = _last_section(sections, base)
    r_rows = _last_section(sections, run)
    lines = [f"| Metric | {base} | {run} | Δ % |", "|---|---|---|---|"]
    for metric in [*b_rows, *(k for k in r_rows if k not in b_rows)]:
        b_cell, r_cell = b_rows.get(metric), r_rows.get(metric)
        b_num, r_num = _number(b_cell), _number(r_cell)
        delta = "n/a"
        if b_num is not None and r_num is not None and b_num != 0:
            delta = f"{(r_num - b_num) / b_num * 100.0:+.1f} %"
        lines.append(f"| {metric} | {b_cell if b_cell is not None else 'n/a'} | "
                     f"{r_cell if r_cell is not None else 'n/a'} | {delta} |")
    return "\n".join(lines) + "\n"


def _fail(msg: str) -> None:
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(2)


def _read_pid(arg_pid: int | None) -> int:
    if arg_pid is not None:
        return arg_pid
    pid_file = os.path.join(ROOT, ".pids", "main.pid")
    try:
        with open(pid_file) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        _fail(f"no server PID in {pid_file} — is the server running? Check ./start.sh --status")
    return -1  # unreachable


def _read_stat(pid: int) -> int:
    with open(f"/proc/{pid}/stat") as f:
        return cpu_ticks(f.read())


def record(args) -> int:
    seconds = int(args.seconds)
    if seconds <= 0:
        _fail("--seconds must be positive")
    if seconds < MIN_SECONDS:
        print(f"warning: --seconds {seconds} < {MIN_SECONDS}: too few hot_path lines for a rate "
              f"(420 recommended)", file=sys.stderr)
    pid = _read_pid(args.pid)
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            cmdline = f.read()
    except OSError:
        _fail(f"process {pid} not found — check ./start.sh --status")
    if not is_server_cmdline(cmdline):
        _fail(f"PID {pid} is not the uvicorn Python process (sg wrapper?)")

    log_path = args.log if os.path.isabs(args.log) else os.path.join(ROOT, args.log)
    if not os.path.isfile(log_path):
        _fail(f"server log {log_path} not found")
    client_log = args.client_log
    if client_log and not os.path.isfile(client_log):
        _fail(f"client log {client_log} not found")

    ticks0 = _read_stat(pid)
    log_size0 = os.path.getsize(log_path)
    client_size0 = os.path.getsize(client_log) if client_log else 0
    t0 = time.monotonic()
    end = t0 + seconds
    while True:
        left = end - time.monotonic()
        if left <= 0:
            break
        time.sleep(min(60.0, left))
        elapsed = time.monotonic() - t0
        if elapsed < seconds:
            print(f"... {int(elapsed)} / {seconds} s", file=sys.stderr)
    try:
        ticks1 = _read_stat(pid)
    except OSError:
        _fail(f"process {pid} ended during the measurement")
    try:
        log_text = read_growth(log_path, log_size0)
        client_text = read_growth(client_log, client_size0) if client_log else None
    except LogShrunk as exc:
        _fail(f"{exc} — the measurement is void, run it again")

    cpu_s = (ticks1 - ticks0) / os.sysconf("SC_CLK_TCK")
    result = {
        "measure_s": seconds,
        "cpu_s": cpu_s,
        "cpu_s_per_min": cpu_s * 60.0 / seconds,
        "routes": window_rates(parse_hot_path(log_text, "client_exec_routes")),
        "ticker": window_rates(parse_hot_path(log_text, "client_exec_ticker")),
        "pos_reasons": window_rates(parse_hot_path(log_text, "client_exec_pos_reasons")),
        "first_steps": first_steps(client_text) if client_text is not None else None,
        "orders": window_rates(parse_hot_path(log_text, "client_exec_orders")),
        "notify": window_rates(parse_hot_path(log_text, "notify")),
        "orders_reads": window_rates(parse_hot_path(log_text, "client_exec_orders_reads")),
        "follow": window_rates(parse_hot_path(log_text, "client_exec_follow")),
        "open_avoid": open_avoid(client_text) if client_text is not None else None,
    }
    table = render_table(result)
    sys.stdout.write(table)
    if args.out:
        stamp = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        with open(args.out, "a", encoding="utf-8") as f:
            f.write(f"\n## {args.label or 'measurement'} — {stamp}\n\n{table}")
    return 0


def compare(args) -> int:
    try:
        with open(args.doc, encoding="utf-8") as f:
            text = f.read()
    except OSError as exc:
        _fail(f"cannot read {args.doc}: {exc}")
    try:
        sys.stdout.write(compare_doc(text, args.base, args.run))
    except KeyError as exc:
        _fail(str(exc.args[0]) if exc.args else str(exc))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    rec = sub.add_parser("record", help="measure one window")
    rec.add_argument("--seconds", type=int, required=True)
    rec.add_argument("--pid", type=int)
    rec.add_argument("--log", default="logs/main.log")
    rec.add_argument("--client-log")
    rec.add_argument("--label", default="")
    rec.add_argument("--out")
    cmp = sub.add_parser("compare", help="compare the last sections of two labels in a measurement document")
    cmp.add_argument("--doc", required=True)
    cmp.add_argument("--base", required=True)
    cmp.add_argument("--run", required=True)
    args = ap.parse_args(argv)
    if args.cmd == "record":
        return record(args)
    if args.cmd == "compare":
        return compare(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
