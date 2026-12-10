# Client execution — E0 baseline

Purpose: the baseline of spec `docs/superpowers/specs/2026-11-25-client-ausfuehrung-design.md` § 7
(measurement and success), taken **before** any client-execution change (E0). The same measurement is
repeated after every stage with the same scenario, so the numbers compare.

What it measures (read-only, `scripts/measure_client_execution.py`): server CPU per minute
(`utime+stime` of the uvicorn process), the client-execution routes `/play/pos`, `/play/worldmap`,
`/play/orders` (from the once-a-minute `hot_path client_exec_routes` lines in `logs/main.log`), the
travel-ticker beats and the prop-action `advance()` / `_advance_run` / `_validate` steps
(`hot_path client_exec_ticker`), and the native client's first step from click to the avatar's first
centimetre (`[native] first_step` lines of the client log).

## Preconditions

- The server runs with the commits of tasks 1–2 (route counters and ticker counters), restarted by the user.
- The world is a **clone** — never the play world.
- The native client is built with task 4 (first-step probe).
- The server must **not restart** during the measuring window; the script aborts when a log shrinks.

## Scenario checklist (the same every run)

1. [ ] The avatar walks freely for 60 s, then takes an armchair by click.
2. [ ] Three NPCs are sent to bed, one after another.
3. [ ] An overland journey is started and keeps running.

## Command

Run from the repo root while the scenario plays (window 420 s):

```bash
./.venv/bin/python scripts/measure_client_execution.py record --seconds 420 --pid $(cat .pids/main.pid) --client-log <export folder>/logs/native-<time>.log --label "E0 baseline" --out docs/superpowers/measurements/2026-11-25-client-ausfuehrung-e0-baseline.md
```

- The PID comes from the PID file written by `start.sh` (`.pids/main.pid`), never from `pgrep -f`: under
  `sg render` that would hit the wrapper. The script additionally checks the process command line and
  aborts otherwise.
- `--client-log` is the current `native-*.log` of the running native client.
- The script appends its section (`## E0 baseline — <ISO time>`) with the filled-in table to this file.

## Result

Empty until the user's run appends its section below. Columns as written by the script:

| Metric | Value | Raw sum | Log line span s | Measured s |
|---|---|---|---|---|
| Server CPU s/min | | | | |
| `/play/pos`/s | | | | |
| `/play/pos`/min | | | | |
| `/play/worldmap`/min | | | | |
| `/play/orders`/min | | | | |
| Ticker beats/min | | | | |
| `advance()`/min | | | | |
| `_advance_run`/min | | | | |
| `_validate` in advance/min | | | | |
| First step median | | n/a | n/a | |

## E0 baseline — 2026-11-25T11:54:42+01:00

| Metric | Value | Raw sum | Log line span s | Measured s |
|---|---|---|---|---|
| Server CPU s/min | 136.4 | 955.0 | n/a | 420 |
| `/play/pos`/s | 0.0 | 0 | 369 | 420 |
| `/play/pos`/min | 0.0 | 0 | 369 | 420 |
| `/play/worldmap`/min | 8.8 | 54 | 369 | 420 |
| `/play/orders`/min | 0.0 | 0 | 369 | 420 |
| Ticker beats/min | 9.6 | 59 | 369 | 420 |
| `advance()`/min | 0.0 | 0 | 369 | 420 |
| `_advance_run`/min | 0.0 | 0 | 369 | 420 |
| `_validate` in advance/min | 0.0 | 0 | 369 | 420 |
| First step median | n/a | n/a | n/a | 420 |

## E0 baseline — 2026-11-25T13:12:19+01:00

| Metric | Value | Raw sum | Log line span s | Measured s |
|---|---|---|---|---|
| Server CPU s/min | 60.5 | 423.2 | n/a | 420 |
| `/play/pos`/s | 0.0 | 4 | 364 | 420 |
| `/play/pos`/min | 0.7 | 4 | 364 | 420 |
| `/play/worldmap`/min | 19.1 | 116 | 364 | 420 |
| `/play/orders`/min | 0.0 | 0 | 364 | 420 |
| Ticker beats/min | 11.5 | 70 | 364 | 420 |
| `advance()`/min | 5.3 | 32 | 364 | 420 |
| `_advance_run`/min | 37.3 | 226 | 364 | 420 |
| `_validate` in advance/min | 37.3 | 226 | 364 | 420 |
| First step median | n/a | n/a | n/a | 420 |

## Runs after E0 (E3–E7)

One run after the last stage replaces the separate E3, E4, E5 and E6 runs: their expectations are cumulative and are
all checked in the same window. The two `E0 baseline` sections above stay as they were; the run compares with the
**second** one (2026-11-25T13:12:19), which covers the scenario.

### Preconditions

- The server runs `main` after the E7 landing (branch `e7-wrapup`), and only **after the orchestrator has pushed
  `main`** — the live server pulls only pushed `main` — restarted by the user.
- Server and AppImage belong together: the native client is the AppImage built from that `main`. An older client
  against this server draws travellers without motion fields as standing and plays the gait without its rate.
- The world is a **clone**, never the play world.
- No restart during the measuring window (the script aborts when a log shrinks).

### Scenario checklist (one, cumulative)

1. [ ] The avatar walks freely for 60 s, then takes an armchair by click.
2. [ ] Three NPCs are sent to bed, one after another.
3. [ ] An overland journey is started and keeps running.
4. [ ] One free pair over 6 m (invite an NPC standing more than 6 m away; the NPC walks to the avatar).
5. [ ] One furniture pair with a finale.
6. [ ] One party journey with two followers (a leader NPC or the avatar with two followers travels to another location).
7. [ ] One NPC crosses the route of the travelling avatar inside the 64 m near ring.
8. [ ] **New in E7:** the avatar leads a party with two followers, walks freely for 60 s and then stops.

### Command

Run from the repo root while the scenario plays (window 420 s), then compare:

```bash
./.venv/bin/python scripts/measure_client_execution.py record --seconds 420 --pid $(cat .pids/main.pid) --client-log <export folder>/logs/native-<time>.log --label "E7 run" --out docs/superpowers/measurements/2026-11-25-client-ausfuehrung-e0-baseline.md
./.venv/bin/python scripts/measure_client_execution.py compare --doc docs/superpowers/measurements/2026-11-25-client-ausfuehrung-e0-baseline.md --base "E0 baseline" --run "E7 run"
```

`compare` takes the LAST section of each label, so `--base "E0 baseline"` is the second baseline (13:12:19). The
script appends its `## E7 run — <ISO time>` section below this one; its table has these rows in addition to the E0
ones: `Orders published/min`, `pair revisions/min`, `travel orders/min`, `orders pushes/min`,
`travel_changed pushes/min`, ``/play/orders` windows/min`, `Follower writes/min`,
`Open-air avoidance agents (max)`, `Open-air avoidance ms/min`.

### Expected (derived, not measured)

| Metric | Expectation | Source |
|---|---|---|
| `/play/pos` in a walking minute | ≤ 42 (`tick` ≈ 30 at the 2 s client interval + events); the reference is the old rate ≈ 180 per walking minute, because E0 did not capture the walk (0.0 and 0.7/min) | E4 reporting rule, spec ` 7 |
| `/play/pos`/min over 420 s | ≤ 13 (two walking minutes ≤ 84 + single events, / 7) | E4, scenario items 1 and 8 |
| `/play/pos` during the avatar's own journey | 0 (no report while its travel order lives; a follower avatar reports nothing either) | E6 |
| `/play/worldmap`/min | unchanged against E0 (19.1/min); the poll schedule is not part of E3–E7 | spec ` 7 |
| `/play/orders`/min | > 0 only after a push, never on a timer | E3 decision 4 |
| `/play/orders` windows/min | 0, also at arrivals of other travellers (decision 4: a window at the route's end does not count as cover); only after a poll pause > 0 | E7 decision 4 |
| `_validate` in advance/min | clearly below 37.3 (only due runs are advanced, an approach flips on its estimate timer) | E3 |
| Ticker beats/min | 6/min while idle, 12/min while a walk, pair or furniture-run order lives, plus 1–2 per journey (crossing and arrival) | E6, `HEARTBEAT_S` 5 s, `_TICK_SECONDS` 10 s |
| travel orders/min | +1 per journey start, +1 per arrival (`ended`), +1 per cancel; a party journey is ONE order | E6 |
| pair revisions/min | ≈ 3/min during a steady tempo rise (`TEMPO_STEP` 0.05 revises about every 4th beat) | E5 decision 6 |
| travel_changed pushes/min | only at start, cancel and refusal at the door; none per beat, none for a pair approach | E5, E6 |
| Follower writes/min | ≤ 2 × the leader's reports in the party minute (≤ 84): a follower is written only after 0.25 m of way since its last write or at the first `stop`; seated or sleeping followers not | E7 Task 7 |
| Party halt | exactly 1 `presence` push per halt (`party_settled`) | E7 Task 7 |
| First step median | one frame after the click (≈ 16.7 ms at 60 fps); E0 did not capture it | E4 |
| Server CPU s/min | lower than E0's 60.5 s/min, no derived number (spec ` 7: "expectation, not measured") | spec ` 7 |
| Open-air avoidance agents (max), ms/min | a measured value without a target (E6 hand-over "measure the cost") | E6 hand-over |

**The ticker beat of 10 s counts as confirmed when the user accepts this run**; otherwise the user changes it
(E6 decision 11).
