#!/usr/bin/env python3
"""Magic Prompt comparison: replay logged image requests on a hub alias with and without Magic Prompt.

Usage:
    ./.venv/bin/python scripts/magic_prompt_compare.py --cases CASES.json --out DIR \
        --logs <clone>/logs --instance <clone>/instance \
        --remote-world 'dev@host:/path/worlds/<world>' [--dry] [--only ID[,ID]]

Never touches a world DB or a running server: it reads request rows from copies of
``logs/image_prompts.jsonl`` (and ``logs/archive/image_prompts_*.jsonl``), the backend entry and
its key from a copy of the instance config, and fetches each reference image by file name from the
remote world with ``ssh find`` + ``scp`` (read-only) into DIR/refs/.

The request is rebuilt the way ``openai_diffusion._generate`` sends it: model alias, prompt, size,
response_format b64_json, ref_images (raw base64, slot order), negative_prompt when the backend takes
one, steps, seed, extra_params, plus ``use_magic_prompt`` true/false sent explicitly per variant.
The size is the one the original render used (its "starting generation" line in the copied main
logs, matched by backend, reference count and start time), else the backend's configured size.
Both variants of a case share one seed, so they differ only in the prompt they send and the flag.

CASES.json: a list of
    {"id": "base_view_1", "occasion": "base_view", "row": "image_prompts.jsonl:5",
     "backend": "Qwen2.1-Turbo-View-Change",          # instance backend entry (default: the row's)
     "variants": ["off", "on"],                        # or objects, see below
     "seed": 4242, "size": "768x1344", "note": "..."}  # all optional
A variant object: {"name": "b_raw_on", "prompt_from": "pose_checked_from", "magic": true} — or with
"prompt_text": "..." instead of "prompt_from" to send a prompt written for the test (the simple photo form).
("off" = {"name": "off", "prompt_from": "final_prompt", "magic": false}, "on" likewise with true).

Writes DIR/results.json (resumable: a variant with an image on disk is not sent again) and
DIR/index.html (cases side by side: image, seconds, the prompt sent, the prompt the hub used).
"""
import argparse
import base64
import datetime as dt
import glob
import html
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

import requests

GEN_LINE = re.compile(r"^(\d\d):(\d\d):(\d\d) \[image_backends\] INFO (.+?): starting generation "
                      r"\(alias (.+?), (\d+)x(\d+), (\d+) reference image")
LOCAL_OFFSET = dt.timedelta(hours=1)  # the server logs in CET; image_prompts stamps are UTC


def load_rows(logs: Path):
    rows = {}
    for f in sorted(glob.glob(str(logs / "archive" / "image_prompts_*.jsonl"))) + [str(logs / "image_prompts.jsonl")]:
        for n, line in enumerate(open(f, encoding="utf-8"), 1):
            if line.strip():
                rows[f"{Path(f).name}:{n}"] = json.loads(line)
    return rows


def gen_lines(logs: Path):
    """Every "starting generation" line with an absolute local time. Archived main logs are named by
    the moment they were rotated (their END); lines carry only HH:MM:SS, so the date is walked
    backwards from the end, one day back whenever the clock jumps forward going backwards."""
    out = []
    files = []
    for f in glob.glob(str(logs / "archive" / "main_*.log")):
        m = re.search(r"main_(\d{8})_(\d{6})\.log$", f)
        files.append((f, dt.datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")))
    cur = logs / "main.log"
    if cur.exists():
        files.append((str(cur), dt.datetime.fromtimestamp(cur.stat().st_mtime)))
    for f, end in files:
        lines = open(f, encoding="utf-8", errors="replace").read().splitlines()
        day, last = end.date(), None
        for line in reversed(lines):
            m = re.match(r"^(\d\d):(\d\d):(\d\d) ", line)
            if not m:
                continue
            t = dt.time(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            if last is not None and t > last:
                day -= dt.timedelta(days=1)
            last = t
            g = GEN_LINE.match(line)
            if g:
                out.append({"at": dt.datetime.combine(day, t), "backend": g.group(4), "alias": g.group(5),
                            "w": int(g.group(6)), "h": int(g.group(7)), "refs": int(g.group(8))})
    return out


def original_size(row, lines):
    start = dt.datetime.fromisoformat(row["starttime"]).replace(tzinfo=None) + LOCAL_OFFSET
    end = dt.datetime.fromisoformat(row["endtime"]).replace(tzinfo=None) + LOCAL_OFFSET
    name = (row.get("backend") or {}).get("name", "")
    n = len(row.get("reference_images") or {})
    hits = [x for x in lines if x["backend"] == name and x["refs"] == n
            and start - dt.timedelta(seconds=5) <= x["at"] <= end + dt.timedelta(seconds=5)]
    if not hits:
        return None
    best = min(hits, key=lambda x: abs((x["at"] - start).total_seconds()))
    return best["w"], best["h"]


def slot_order(refs: dict):
    def key(t):
        m = re.search(r"(\d+)$", t)
        return (0, int(m.group(1))) if m else (1, t)
    return [(t, refs[t]) for t in sorted(refs, key=key) if refs[t]]


def fetch_ref(name: str, remote: str, cache: Path, before: dt.datetime):
    local = cache / Path(name).name
    if local.exists():
        return local
    host, world = remote.split(":", 1)
    cmd = f"find {shlex.quote(world)} -name {shlex.quote(Path(name).name)} -printf '%T@ %p\\n'"
    res = subprocess.run(["ssh", "-o", "BatchMode=yes", host, cmd], capture_output=True, text=True, timeout=300)
    found = []
    for line in res.stdout.splitlines():
        ts, _, path = line.partition(" ")
        found.append((float(ts), path))
    if not found:
        return None
    earlier = [f for f in found if f[0] <= before.timestamp() + 600]
    path = max(earlier or found)[1]
    cache.mkdir(parents=True, exist_ok=True)
    data = subprocess.run(["ssh", "-o", "BatchMode=yes", host, f"cat {shlex.quote(path)}"],
                          capture_output=True, check=True, timeout=300).stdout
    local.write_bytes(data)
    return local


def variants_of(case):
    out = []
    for v in case.get("variants") or ["off", "on"]:
        if isinstance(v, str):
            v = {"name": v, "prompt_from": "final_prompt", "magic": v == "on"}
        out.append(v)
    return out


def payload_for(row, backend, prompt, size, seed, ref_paths, magic):
    p = {"model": backend["model"], "prompt": prompt, "size": f"{size[0]}x{size[1]}",
         "response_format": "b64_json"}
    if ref_paths:
        p["ref_images"] = [base64.b64encode(Path(x).read_bytes()).decode() for x in ref_paths]
    if int(backend.get("num_inference_steps") or 0):
        p["steps"] = int(backend["num_inference_steps"])
    neg = row.get("negative_prompt") or ""
    if neg and str(backend.get("supports_negative_prompt", "yes")) == "yes":
        p["negative_prompt"] = neg
    if seed:
        p["seed"] = seed
    p["use_magic_prompt"] = bool(magic)
    extra = backend.get("extra_params") or ""
    if extra:
        p.update(json.loads(extra) if isinstance(extra, str) else extra)
    return p


def render_html(out: Path, results):
    css = ("body{font:14px sans-serif;margin:16px;background:#111;color:#ddd}table{border-collapse:collapse}"
           "td{vertical-align:top;border:1px solid #333;padding:6px;max-width:440px}img{max-width:420px}"
           "details{white-space:pre-wrap;font-size:12px;color:#aaa}h2{margin:24px 0 6px}")
    parts = [f"<!doctype html><meta charset=utf-8><title>Magic Prompt comparison</title><style>{css}</style>",
             f"<h1>Magic Prompt comparison — {html.escape(out.name)}</h1>"]
    for case in results["cases"]:
        parts.append(f"<h2>{html.escape(case['id'])} — {html.escape(case.get('occasion', ''))}</h2>")
        parts.append(f"<div>{html.escape(case['backend'])} · {html.escape(case['row'])} · "
                     f"{case['size'][0]}x{case['size'][1]} ({html.escape(case['size_source'])}) · seed {case['seed']}"
                     f"{' · ' + html.escape(case['note']) if case.get('note') else ''}</div>")
        if case.get("refs"):
            parts.append("<div>refs: " + " ".join(
                f'<img style="max-width:120px" src="refs/{html.escape(Path(r).name)}">' for r in case["refs"]) + "</div>")
        parts.append("<table><tr>")
        for v in case["variants"]:
            parts.append(f"<td><b>{html.escape(v['name'])}</b> — Magic {'on' if v['magic'] else 'off'} · "
                         f"{v.get('seconds', '–')} s<br>")
            if v.get("image"):
                parts.append(f'<a href="{html.escape(v["image"])}"><img src="{html.escape(v["image"])}"></a>')
            if v.get("error"):
                parts.append(f"<div style='color:#f77'>{html.escape(v['error'])}</div>")
            parts.append(f"<details><summary>prompt sent</summary>{html.escape(v.get('prompt', ''))}</details>")
            if v.get("revised_prompt"):
                parts.append(f"<details><summary>prompt the hub used</summary>{html.escape(v['revised_prompt'])}</details>")
            parts.append("</td>")
        parts.append("</tr></table>")
    (out / "index.html").write_text("\n".join(parts), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--logs", required=True)
    ap.add_argument("--instance", required=True)
    ap.add_argument("--remote-world", required=True)
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    cases = json.load(open(a.cases, encoding="utf-8"))
    only = {x for x in a.only.split(",") if x}
    cfg = json.load(open(Path(a.instance) / "config.json"))
    secrets = json.load(open(Path(a.instance) / "secrets.json"))
    backends = {b["name"]: b for b in cfg["image_generation"]["backends"]}
    keys = secrets.get("image_generation", {}).get("backends", {})
    rows, lines = load_rows(Path(a.logs)), gen_lines(Path(a.logs))
    res_file = out / "results.json"
    results = json.load(open(res_file)) if res_file.exists() else {"cases": []}
    done = {c["id"]: c for c in results["cases"]}
    for case in cases:
        if only and case["id"] not in only:
            continue
        row = rows[case["row"]]
        bname = case.get("backend") or row["backend"]["name"]
        backend = backends[bname]
        if "Ideogram" in backend["model"] or not str(backend.get("api_url", "")).startswith("http://192.168."):
            sys.exit(f"{case['id']}: {bname} is not a local hub alias to compare — refused")
        started = dt.datetime.fromisoformat(row["starttime"])
        refs = []
        for _title, name in slot_order(row.get("reference_images") or {}):
            p = fetch_ref(name, a.remote_world, out / "refs", started)
            if p is None:
                print(f"{case['id']}: reference {name} not found on the remote world", file=sys.stderr)
                break
            refs.append(str(p))
        if len(refs) != len(row.get("reference_images") or {}):
            continue
        size = tuple(int(x) for x in case["size"].split("x")) if case.get("size") else original_size(row, lines)
        size_source = "case" if case.get("size") else ("log" if size else "backend")
        size = size or (int(backend.get("width") or 1024), int(backend.get("height") or 1024))
        seed = int(case.get("seed") or (row.get("seed") if (row.get("seed") or 0) > 0 else 4242))
        entry = done.get(case["id"]) or {"id": case["id"], "variants": []}
        entry.update({"occasion": case.get("occasion", ""), "row": case["row"], "backend": bname,
                      "size": list(size), "size_source": size_source, "seed": seed,
                      "refs": refs, "note": case.get("note", "")})
        by_name = {v["name"]: v for v in entry["variants"]}
        for v in variants_of(case):
            prompt = v.get("prompt_text") or row.get(v.get("prompt_from") or "final_prompt") or ""
            rec = by_name.get(v["name"]) or {"name": v["name"]}
            rec.update({"magic": bool(v["magic"]), "prompt": prompt, "prompt_from": v.get("prompt_from") or "final_prompt"})
            img = f"img/{case['id']}__{v['name']}.png"
            payload = payload_for(row, backend, prompt, size, seed, refs, v["magic"])
            if a.dry:
                shown = {k: (f"<{len(x)} refs>" if k == "ref_images" else x) for k, x in payload.items()}
                print(json.dumps({"case": case["id"], "variant": v["name"], "payload": shown}, ensure_ascii=False)[:3000])
                continue
            if rec.get("image") and (out / rec["image"]).exists():
                by_name[v["name"]] = rec
                continue
            key = (keys.get(bname) or {}).get("api_key", "")
            t0 = time.monotonic()
            try:
                r = requests.post(f"{backend['api_url'].rstrip('/')}/v1/images/generations", json=payload,
                                  headers={"Authorization": f"Bearer {key}"}, timeout=1800)
                r.raise_for_status()
                body = r.json()
                data = (body.get("data") or [{}])[0]
                (out / "img").mkdir(exist_ok=True)
                (out / img).write_bytes(base64.b64decode(data["b64_json"]))
                rec.update({"image": img, "revised_prompt": data.get("revised_prompt", ""), "error": ""})
            except Exception as e:  # noqa: BLE001 — recorded per variant, the run goes on
                rec["error"] = f"{type(e).__name__}: {str(e)[:300]}"
            rec["seconds"] = round(time.monotonic() - t0, 1)
            by_name[v["name"]] = rec
            print(f"{case['id']} {v['name']}: {rec['seconds']} s {rec.get('error') or ''}", flush=True)
            entry["variants"] = list(by_name.values())
            done[case["id"]] = entry
            results["cases"] = list(done.values())
            res_file.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
            render_html(out, results)
        entry["variants"] = list(by_name.values())
        done[case["id"]] = entry
    if not a.dry:
        results["cases"] = list(done.values())
        res_file.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
        render_html(out, results)


if __name__ == "__main__":
    main()
