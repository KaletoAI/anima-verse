#!/usr/bin/env python3
"""Smoke run for the READ-ONLY client-execution measurement script.

``scripts/measure_client_execution.py`` reads the server's CPU ticks from
``/proc/<pid>/stat``, the ``hot_path`` lines that grew in ``logs/main.log``
and the ``[native] first_step`` lines of the native client log, and renders
one Markdown table. This smoke checks its pure functions only — no server,
no world, no DB, no HTTP. Every expectation is derived by hand below.

Hand-derived expectations
-------------------------

[M1] "4242 (python3) S 1 2 3 4 5 6 7 8 9 10 300 50 0 0 ..." -> split after
     the LAST ")": index 0 = "S", 1..10 = "1".."10", index 11 = "300"
     (utime, field 14), index 12 = "50" (stime, field 15) -> 300 + 50 = 350.
[M1b] "4242 (uvicorn (w) 1) S 1 2 3 4 5 6 7 8 9 10 300 50 0 0" -> the
     command name itself holds ")" ; splitting after the LAST ")" gives the
     same tail as M1 -> 350.
[M2] client_exec_routes lines at 10:00:05 (pos=100), 10:01:05 (pos=180,
     worldmap=20), 10:02:05 (pos=180, worldmap=20). The first line covers a
     window that began before the first timestamp, so it is dropped; sums
     pos = 180 + 180 = 360, worldmap = 20 + 20 = 40; span = 10:02:05 -
     10:00:05 = 120 s -> rates per minute pos = 360 / 120 * 60 = 180.0,
     worldmap = 40 / 120 * 60 = 20.0 (pos per second = 180 / 60 = 3.0),
     sums == {pos: 360, worldmap: 40}, span_s == 120.
[M3] midnight: 23:59:30 beat=12, 00:00:30 beat=12 -> 00:00:30 is 30 s and
     23:59:30 is 86370 s; the difference wraps (30 - 86370 + 86400) = 60 s.
     First line dropped -> 12 / 60 * 60 = 12.0 per minute, span_s == 60.
[M4] one single line -> None; render_table shows "n/a" for its rows.
[M9] the report reasons of /play/pos (plan E4): client_exec_pos_reasons lines
     at 10:00:05 (tick=7 — the minute BEFORE the window, dropped like every
     first line) and 10:02:05 (tick=30 stop=4). The window is the same as
     M2: 10:02:05 - 10:00:05 = 120 s = 2 min, so the table shows
     "`/play/pos` tick/min" = 30 / 2 = 15.0 (raw 30), "stop/min" = 4 / 2 =
     2.0 (raw 4), and "room/min", "action/min", "location/min" = 0 / 2 = 0.0
     (raw 0) — a reason without a count in the window is 0, not n/a.
     Without any pos_reasons line the five rows read n/a (M4 input).
[M10] the counters of plan E7 Task 9, one line per name at 10:00:05 (the minute
     BEFORE the window, dropped), 10:01:05 and 10:02:05 -> every window spans
     10:02:05 - 10:00:05 = 120 s = 2 min:
     client_exec_orders  10:01:05 pair:rev=4 travel:new=2 walk:new=6,
                         10:02:05 pair:rev=2 travel:rev=2 walk:new=4
       -> "Orders published/min" = (4+2+6 + 2+2+4) / 2 = 20 / 2 = 10.0 (raw 20),
          "pair revisions/min" = (4 + 2) / 2 = 3.0 (raw 6),
          "travel orders/min" = (travel:new 2 + travel:rev 2) / 2 = 2.0 (raw 4).
     notify  10:01:05 orders:motion_orders.<lambda>=8
                      presence:travel_engine.start_journey=1 presence:party_trail.x=5,
             10:02:05 orders:keyed_lock._release=4
                      presence:travel_engine.cancel_journey=1
                      presence:travel_engine._settle_arrival=2
       -> "orders pushes/min" = every orders:* key = (8 + 4) / 2 = 6.0 (raw 12);
          "travel_changed pushes/min" = the presence keys of the three callers of
          sync_topics.travel_changed (start_journey, cancel_journey,
          _settle_arrival — ``_caller()`` names the first frame outside
          sync_topics) = (1 + 1 + 2) / 2 = 2.0 (raw 4); the party_trail presence
          key is not a travel_changed push.
     client_exec_orders_reads  10:01:05 since=40 windows=1, 10:02:05 since=30
       windows=1 -> "``/play/orders`` windows/min" = 2 / 2 = 1.0 (raw 2).
     client_exec_follow  10:01:05 reports=30 writes=50, 10:02:05 reports=20
       writes=30 -> "Follower writes/min" = 80 / 2 = 40.0 (raw 80).
     Without these lines all five rows read n/a.
[M11] client log with "[native] open_avoid agents_max=3 ms=12.0" and
     "[native] open_avoid agents_max=5 ms=18.0", measured 120 s: "Open-air
     avoidance agents (max)" = max(3, 5) = 5; "Open-air avoidance ms/min" =
     (12.0 + 18.0) / 120 s * 60 = 15.0 (raw 30.0). No client log -> n/a.
[M12] compare over a hand-written document: "## E0 baseline — 2026-11-25T11:54:42"
     with ``/play/pos``/min 99.0, "## E0 baseline — 2026-11-25T13:12:19" with 0.7
     (the LAST section of the prefix counts), "## E7 run — 2026-12-10T10:00:00"
     with 12.0: delta = (12.0 - 0.7) / 0.7 * 100 = 11.3 / 0.7 * 100 = 1614.2857..
     -> "+1614.3 %". "Orders published/min" exists only in E7 -> base "n/a",
     delta "n/a"; "``advance()``/min" exists only in E0 -> run "n/a", delta n/a;
     "First step median" n/a in both -> delta n/a; a value of 0.0 in the base
     ("``/play/orders``/min" 0.0 -> 3.0) has no relative change -> delta n/a.
     An unknown prefix raises KeyError.
[M5] client log with click_walk ms=20.0, prop_offer ms=1450.0, prop_offer
     timeout -> [("click_walk", 20.0), ("prop_offer", 1450.0),
     ("prop_offer", None)]; table: median of {20.0, 1450.0} = (20.0 +
     1450.0) / 2 = 735.0 ms, n = 2, timeouts = 1.
[M6] lines of other names ("hot_path notify ...") and non-hot_path lines
     are ignored: parse_hot_path(text, "client_exec_routes") returns only the
     three M2 lines.
[M7] is_server_cmdline: "/x/.venv/bin/python -m uvicorn app.server:app"
     -> True (basename "python", argument "uvicorn"); "sg render -c 'exec
     setsid ... uvicorn ...'" -> False (first argument "sg");
     "/usr/bin/python3 -m http.server" -> False (no uvicorn argument).
[M8] read_growth on a temp file: start size 10, file now 25 bytes -> exactly
     the 15 new bytes; start 25, file now 5 bytes -> LogShrunk.

Usage:  ./.venv/bin/python scripts/smoke_measure_client_execution.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import measure_client_execution as m  # noqa: E402

FAILS = []


def check(label, got, want):
    ok = got == want
    print(f"[{'ok' if ok else 'FAIL'}] {label}: {got!r}" + ("" if ok else f" (want {want!r})"))
    if not ok:
        FAILS.append(label)


def hp(ts, name, rest):
    return f"{ts} [hot_path] INFO hot_path {name} {rest}"


# [M1] / [M1b]
check("M1 cpu_ticks", m.cpu_ticks("4242 (python3) S 1 2 3 4 5 6 7 8 9 10 300 50 0 0 0 0"), 350)
check("M1b cpu_ticks last paren", m.cpu_ticks("4242 (uvicorn (w) 1) S 1 2 3 4 5 6 7 8 9 10 300 50 0 0"), 350)

# [M2] + [M6]
routes_text = "\n".join([
    "10:00:00 [main] INFO server started",
    hp("10:00:05", "client_exec_routes", "POST:/play/pos=100"),
    hp("10:00:30", "notify", "presence:x.y=4"),
    hp("10:01:05", "client_exec_routes", "POST:/play/pos=180 GET:/play/worldmap=20"),
    "10:01:10 [hot_path] INFO something else client_exec_routes POST:/play/pos=9",
    hp("10:02:05", "client_exec_routes", "POST:/play/pos=180 GET:/play/worldmap=20"),
    hp("10:02:06", "client_exec_routes_x", "POST:/play/pos=7"),
])
lines = m.parse_hot_path(routes_text, "client_exec_routes")
check("M6 only the three named lines", lines, [
    (36005, {"POST:/play/pos": 100}),
    (36065, {"POST:/play/pos": 180, "GET:/play/worldmap": 20}),
    (36125, {"POST:/play/pos": 180, "GET:/play/worldmap": 20}),
])
w = m.window_rates(lines)
check("M2 rates", w and w["rates"], {"POST:/play/pos": 180.0, "GET:/play/worldmap": 20.0})
check("M2 sums", w and w["sums"], {"POST:/play/pos": 360, "GET:/play/worldmap": 40})
check("M2 span", w and w["span_s"], 120)

# [M3]
mid = m.parse_hot_path("\n".join([hp("23:59:30", "client_exec_ticker", "beat=12"),
                                  hp("00:00:30", "client_exec_ticker", "beat=12")]),
                       "client_exec_ticker")
w3 = m.window_rates(mid)
check("M3 rates", w3 and w3["rates"], {"beat": 12.0})
check("M3 span", w3 and w3["span_s"], 60)

# [M4]
one = m.parse_hot_path(hp("10:00:05", "client_exec_ticker", "beat=12"), "client_exec_ticker")
check("M4 one line -> None", m.window_rates(one), None)

# [M5]
client_text = "\n".join([
    "some godot line",
    "[native] first_step source=click_walk ms=20.0 frames=1",
    "[native] first_step source=prop_offer ms=1450.0 frames=87",
    "[native] first_step source=prop_offer timeout",
])
steps = m.first_steps(client_text)
check("M5 first_steps", steps, [("click_walk", 20.0), ("prop_offer", 1450.0), ("prop_offer", None)])

table = m.render_table({
    "measure_s": 120,
    "cpu_s_per_min": None,
    "routes": w,
    "ticker": m.window_rates(one),   # M4: a single line -> n/a
    "first_steps": steps,
})
rows = {ln.split("|")[1].strip(): [c.strip() for c in ln.split("|")[2:-1]]
        for ln in table.splitlines() if ln.startswith("|") and not ln.startswith("|---")}
check("M2 table pos/s", rows.get("`/play/pos`/s", [None])[0], "3.0")
check("M2 table pos/min", rows.get("`/play/pos`/min", [None])[:3], ["180.0", "360", "120"])
check("M2 table worldmap/min", rows.get("`/play/worldmap`/min", [None])[0], "20.0")
check("M2 table orders/min absent key -> 0.0", rows.get("`/play/orders`/min", [None])[0], "0.0")
check("M4 table cpu n/a", rows.get("Server CPU s/min", [None])[0], "n/a")
check("M4 table beats n/a", rows.get("Ticker beats/min", [None])[0], "n/a")
check("M4 table advance n/a", rows.get("`advance()`/min", [None])[0], "n/a")
first = [v for k, v in rows.items() if k.startswith("First step")]
check("M5 table median", first and first[0][0], "735.0 ms (n=2, timeouts=1)")
for reason in ("tick", "stop", "room", "action", "location"):
    check(f"M4 table {reason}/min n/a without pos_reasons lines",
          rows.get(f"`/play/pos` {reason}/min", [None])[0], "n/a")

# [M9]
reasons_text = "\n".join([
    hp("10:00:05", "client_exec_pos_reasons", "tick=7"),
    hp("10:01:05", "client_exec_routes", "POST:/play/pos=9"),
    hp("10:02:05", "client_exec_pos_reasons", "tick=30 stop=4"),
])
w9 = m.window_rates(m.parse_hot_path(reasons_text, "client_exec_pos_reasons"))
check("M9 window span", w9 and w9["span_s"], 120)
table9 = m.render_table({"measure_s": 120, "cpu_s_per_min": None,
                         "routes": None, "ticker": None, "first_steps": None,
                         "pos_reasons": w9})
rows9 = {ln.split("|")[1].strip(): [c.strip() for c in ln.split("|")[2:-1]]
         for ln in table9.splitlines() if ln.startswith("|") and not ln.startswith("|---")}
check("M9 tick/min", rows9.get("`/play/pos` tick/min", [None])[:3], ["15.0", "30", "120"])
check("M9 stop/min", rows9.get("`/play/pos` stop/min", [None])[:3], ["2.0", "4", "120"])
for reason in ("room", "action", "location"):
    check(f"M9 {reason}/min", rows9.get(f"`/play/pos` {reason}/min", [None])[:2], ["0.0", "0"])

# [M10]
e7_text = "\n".join([
    hp("10:00:05", "client_exec_orders", "walk:new=99"),
    hp("10:00:05", "notify", "orders:a.b=50 presence:travel_engine.start_journey=9"),
    hp("10:00:05", "client_exec_orders_reads", "windows=9"),
    hp("10:00:05", "client_exec_follow", "writes=7"),
    hp("10:01:05", "client_exec_orders", "pair:rev=4 travel:new=2 walk:new=6"),
    hp("10:01:05", "notify", "orders:motion_orders.<lambda>=8 presence:travel_engine.start_journey=1 "
                             "presence:party_trail.x=5"),
    hp("10:01:05", "client_exec_orders_reads", "since=40 windows=1"),
    hp("10:01:05", "client_exec_follow", "reports=30 writes=50"),
    hp("10:02:05", "client_exec_orders", "pair:rev=2 travel:rev=2 walk:new=4"),
    hp("10:02:05", "notify", "orders:keyed_lock._release=4 presence:travel_engine.cancel_journey=1 "
                             "presence:travel_engine._settle_arrival=2"),
    hp("10:02:05", "client_exec_orders_reads", "since=30 windows=1"),
    hp("10:02:05", "client_exec_follow", "reports=20 writes=30"),
])
r10 = {"measure_s": 120, "cpu_s_per_min": None, "routes": None, "ticker": None,
       "first_steps": None}
for key, name in (("orders", "client_exec_orders"), ("notify", "notify"),
                  ("orders_reads", "client_exec_orders_reads"), ("follow", "client_exec_follow")):
    r10[key] = m.window_rates(m.parse_hot_path(e7_text, name))
rows10 = {ln.split("|")[1].strip(): [c.strip() for c in ln.split("|")[2:-1]]
          for ln in m.render_table(r10).splitlines()
          if ln.startswith("|") and not ln.startswith("|---")}
check("M10 orders published", rows10.get("Orders published/min", [None])[:3], ["10.0", "20", "120"])
check("M10 pair revisions", rows10.get("pair revisions/min", [None])[:2], ["3.0", "6"])
check("M10 travel orders", rows10.get("travel orders/min", [None])[:2], ["2.0", "4"])
check("M10 orders pushes", rows10.get("orders pushes/min", [None])[:2], ["6.0", "12"])
check("M10 travel_changed pushes", rows10.get("travel_changed pushes/min", [None])[:2], ["2.0", "4"])
check("M10 windows", rows10.get("`/play/orders` windows/min", [None])[:2], ["1.0", "2"])
check("M10 follower writes", rows10.get("Follower writes/min", [None])[:2], ["40.0", "80"])
labels10 = [k for k in rows10 if k != "Metric"]
want_order = ["Orders published/min", "pair revisions/min", "travel orders/min", "orders pushes/min",
              "travel_changed pushes/min", "`/play/orders` windows/min", "Follower writes/min",
              "Open-air avoidance agents (max)", "Open-air avoidance ms/min"]
check("M10 row order", [k for k in labels10 if k in want_order], want_order)
empty_rows = {ln.split("|")[1].strip(): [c.strip() for c in ln.split("|")[2:-1]]
              for ln in m.render_table({"measure_s": 120}).splitlines()
              if ln.startswith("|") and not ln.startswith("|---")}
for label in want_order:
    check(f"M10 {label} n/a without lines", empty_rows.get(label, [None])[0], "n/a")

# [M11]
avoid_text = "\n".join([
    "some godot line",
    "[native] open_avoid agents_max=3 ms=12.0",
    "[native] first_step source=click_walk ms=20.0 frames=1",
    "[native] open_avoid agents_max=5 ms=18.0",
])
check("M11 open_avoid lines", m.open_avoid(avoid_text), [(3, 12.0), (5, 18.0)])
rows11 = {ln.split("|")[1].strip(): [c.strip() for c in ln.split("|")[2:-1]]
          for ln in m.render_table({"measure_s": 120, "open_avoid": m.open_avoid(avoid_text)}).splitlines()
          if ln.startswith("|") and not ln.startswith("|---")}
check("M11 agents max", rows11.get("Open-air avoidance agents (max)", [None])[0], "5")
check("M11 ms/min", rows11.get("Open-air avoidance ms/min", [None])[:2], ["15.0", "30.0"])

# [M12]
doc = "\n".join([
    "# Doc", "", "## Preconditions", "", "| Metric | Value |", "|---|---|", "| `/play/pos`/min | 55.0 |", "",
    "## E0 baseline — 2026-11-25T11:54:42+01:00", "",
    "| Metric | Value | Raw sum | Log line span s | Measured s |", "|---|---|---|---|---|",
    "| `/play/pos`/min | 99.0 | 9 | 364 | 420 |", "",
    "## E0 baseline — 2026-11-25T13:12:19+01:00", "",
    "| Metric | Value | Raw sum | Log line span s | Measured s |", "|---|---|---|---|---|",
    "| `/play/pos`/min | 0.7 | 4 | 364 | 420 |",
    "| `/play/orders`/min | 0.0 | 0 | 364 | 420 |",
    "| `advance()`/min | 5.3 | 32 | 364 | 420 |",
    "| First step median | n/a | n/a | n/a | 420 |", "",
    "## Runs after E0 (E3–E7)", "", "| Metric | Value |", "|---|---|", "| `/play/pos`/min | 42.0 |", "",
    "## E7 run — 2026-12-10T10:00:00+01:00", "",
    "| Metric | Value | Raw sum | Log line span s | Measured s |", "|---|---|---|---|---|",
    "| `/play/pos`/min | 12.0 | 84 | 420 | 420 |",
    "| `/play/orders`/min | 3.0 | 21 | 420 | 420 |",
    "| First step median | n/a | n/a | n/a | 420 |",
    "| Orders published/min | 10.0 | 70 | 420 | 420 |", "",
])
cmp_table = m.compare_doc(doc, "E0 baseline", "E7 run")
cmp_rows = {ln.split("|")[1].strip(): [c.strip() for c in ln.split("|")[2:-1]]
            for ln in cmp_table.splitlines() if ln.startswith("|") and not ln.startswith("|---")}
check("M12 header", cmp_table.splitlines()[0], "| Metric | E0 baseline | E7 run | Δ % |")
check("M12 pos/min", cmp_rows.get("`/play/pos`/min"), ["0.7", "12.0", "+1614.3 %"])
check("M12 base zero", cmp_rows.get("`/play/orders`/min"), ["0.0", "3.0", "n/a"])
check("M12 only in base", cmp_rows.get("`advance()`/min"), ["5.3", "n/a", "n/a"])
check("M12 both n/a", cmp_rows.get("First step median"), ["n/a", "n/a", "n/a"])
check("M12 only in run", cmp_rows.get("Orders published/min"), ["n/a", "10.0", "n/a"])
try:
    m.compare_doc(doc, "E9 run", "E7 run")
    check("M12 unknown prefix raises", "no raise", "KeyError")
except KeyError:
    check("M12 unknown prefix raises", "KeyError", "KeyError")

# [M7]
check("M7 python uvicorn", m.is_server_cmdline(b"/x/.venv/bin/python\0-m\0uvicorn\0app.server:app\0"), True)
check("M7 sg wrapper", m.is_server_cmdline(
    b"sg\0render\0-c\0exec setsid /x/.venv/bin/python -m uvicorn app.server:app\0"), False)
check("M7 no uvicorn", m.is_server_cmdline(b"/usr/bin/python3\0-m\0http.server\0"), False)

# [M8]
with tempfile.TemporaryDirectory() as td:
    p = os.path.join(td, "log.txt")
    with open(p, "wb") as f:
        f.write(b"0123456789")
    start = os.path.getsize(p)
    with open(p, "ab") as f:
        f.write(b"ABCDEFGHIJKLMNO")
    check("M8 growth", m.read_growth(p, start), "ABCDEFGHIJKLMNO")
    with open(p, "wb") as f:
        f.write(b"short")
    try:
        m.read_growth(p, 25)
        check("M8 shrunk raises", "no raise", "LogShrunk")
    except m.LogShrunk:
        check("M8 shrunk raises", "LogShrunk", "LogShrunk")

if FAILS:
    print(f"FAIL: {len(FAILS)} check(s): {', '.join(FAILS)}")
    sys.exit(1)
print("PASS")
