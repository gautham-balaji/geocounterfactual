"""Record a live run for DEMO_MODE replay.

Runs one simulation through a running backend, exactly as the frontend
does (POST /api/simulate/async, then the SSE stream), and saves everything
the replay needs into backend/static/demo_cache/: each streamed event, the
final payload and, base64-embedded, every PNG the payload points to. The
recording is self-contained, so it survives the server pruning old runs and
can be copied to another machine.

The backend must be running with DEMO_MODE off -- with it on, a recorded
request would be answered by the old recording -- and with the generator
you want on screen. A run that fell back to the stub, used synthetic
imagery or was not approved by the critic is refused unless explicitly
allowed: a demo should replay the run you would want to show live.

Each recording costs one live run: one planner call to Gemini and the
generator passes on the GPU. Replays cost nothing.

Usage (backend on :8000, DEMO_MODE=false):
    python -m backend.scripts.cache_demo_run --region kadapa --preset checkdams
    python -m backend.scripts.cache_demo_run --region anantapur \\
        --prompt "Dig 5 farm ponds to harvest monsoon runoff."
    python -m backend.scripts.cache_demo_run --list

Presets are read from src/data/mockData.js, so the recorded text is
character-for-character the text the preset button sends. Matching ignores
case, spacing and a trailing full stop, nothing else: replay a free-text
prompt by typing it the same way.

Then set DEMO_MODE=true in backend/.env and restart uvicorn.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

import requests

from backend import demo_cache
from backend.config import REPO_ROOT, settings

MOCK_DATA = REPO_ROOT / "src" / "data" / "mockData.js"
STREAM_TIMEOUT_S = 20 * 60      # a cold Colab start plus three passes

# The marker generator_node writes when the primary generator failed.
FALLBACK_MARKER = "Scene is NOT diffusion output"


class RecordingRefused(RuntimeError):
    pass


def preset_text(region_id: str, preset_id: str) -> str:
    """The text a region's preset button sends, from mockData.js."""
    source = MOCK_DATA.read_text(encoding="utf-8")
    region = re.search(rf"\n\s*id: '{re.escape(region_id)}',(.*?)\n  \}}",
                       source, re.S)
    if region is None:
        raise SystemExit(f"Region '{region_id}' is not in {MOCK_DATA.name}")
    found = re.findall(r"id: '([^']+)',\s*title: '[^']*',\s*text: '([^']*)'",
                       region.group(1))
    presets = dict(found)
    if preset_id not in presets:
        raise SystemExit(f"Preset '{preset_id}' not found for {region_id}; "
                         f"available: {', '.join(presets) or 'none'}")
    return presets[preset_id]


def sse_events(response: requests.Response) -> Iterator[Tuple[str, str]]:
    """(event, data) pairs from a text/event-stream response."""
    event, data = "message", []
    for raw in response.iter_lines(decode_unicode=True):
        line = raw if raw is not None else ""
        if not line:
            if data:
                yield event, "\n".join(data)
            event, data = "message", []
        elif line.startswith(":"):
            continue                       # keep-alive comment
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip(" "))
    if data:
        yield event, "\n".join(data)


def _describe(data: Dict[str, Any]) -> str:
    verdict = data.get("verdict")
    if verdict:
        return (f"critic pass {verdict['iteration']}: {verdict['outcome']} "
                f"(score {verdict['score']})")
    return f"{data.get('node')} done -> {data.get('next') or 'end'}"


def run_live(api: str, region_id: str, text: str,
             years: int) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Run once through the API; return (recorded events, final payload)."""
    resp = requests.post(f"{api}/api/simulate/async", timeout=60, json={
        "region_id": region_id, "intervention_text": text,
        "target_years": years})
    if not resp.ok:
        raise RecordingRefused(f"Could not start the run: HTTP "
                               f"{resp.status_code} {resp.text[:300]}")
    job_id = resp.json()["job_id"]

    events: List[Dict[str, Any]] = []
    started = time.time()
    with requests.get(f"{api}/api/stream/{job_id}", stream=True,
                      timeout=(30, STREAM_TIMEOUT_S),
                      headers={"Accept": "text/event-stream"}) as stream:
        stream.raise_for_status()
        for event, raw in sse_events(stream):
            elapsed = round(time.time() - started, 2)
            if event in ("start", "node"):
                data = json.loads(raw)
                events.append({"event": event, "data": data, "t": elapsed})
                if event == "node":
                    print(f"  {elapsed:7.1f}s  {_describe(data)}")
            elif event == "complete":
                return events, json.loads(raw)
            elif event == "error":
                message = json.loads(raw).get("message", raw)
                raise RecordingRefused(f"The pipeline failed: {message}")
    raise RecordingRefused("The stream ended without a result.")


def check_payload(payload: Dict[str, Any], allow_stub: bool,
                  allow_unapproved: bool) -> List[str]:
    """Reasons this run should not become a demo recording."""
    problems = []
    texts = [e.get("text", "") for e in payload.get("execution_logs") or []]
    if any(FALLBACK_MARKER in t for t in texts) and not allow_stub:
        problems.append("the generator fell back to the stub mid-run (is the "
                        "Colab tunnel up?); pass --allow-stub to keep it")
    if payload.get("generator_backend") == "stub" and not allow_stub:
        problems.append("the backend's generator is the stub; pass "
                        "--allow-stub to record placeholder imagery")
    if payload.get("scene_source") == "synthetic":
        problems.append("the baseline is SYNTHETIC imagery (Earth Engine "
                        "unavailable and the region not pre-baked)")
    if not payload.get("is_approved") and not allow_unapproved:
        problems.append(f"the critic did not approve the scene (score "
                        f"{payload.get('plausibility_score')}); pass "
                        f"--allow-unapproved to keep it")
    return problems


def record(args: argparse.Namespace) -> int:
    api = args.api.rstrip("/")
    text = (preset_text(args.region, args.preset) if args.preset
            else args.prompt)
    path = demo_cache.cache_path(args.region, text)
    if path.exists() and not args.force:
        print(f"Already recorded: {path}\nPass --force to replace it.")
        return 1

    try:
        health = requests.get(f"{api}/api/health", timeout=30).json()
    except requests.RequestException as exc:
        print(f"Backend not reachable at {api} ({exc}). Start uvicorn first.")
        return 1
    if health.get("demo_mode"):
        print("The backend is in DEMO_MODE, so it would replay recordings "
              "instead of running. Set DEMO_MODE=false, restart, record, "
              "then switch it back on.")
        return 1
    # Checked before the run as well as after it: a run costs a Gemini call
    # and GPU time, so it should not be spent on a recording that will be
    # refused anyway.
    if health.get("generator_backend") == "stub" and not args.allow_stub:
        print("The backend's generator is the stub, so the recording would "
              "show placeholder imagery. Set GENERATOR_BACKEND=remote (with "
              "the Colab URL) and restart, or pass --allow-stub.")
        return 1

    print(f"Recording {args.region}: {text!r}")
    print(f"  generator {health.get('generator_backend')}, planner "
          f"{health.get('planner_model')}, Earth Engine {health.get('gee')}")
    try:
        events, payload = run_live(api, args.region, text, args.years)
        problems = check_payload(payload, args.allow_stub,
                                 args.allow_unapproved)
        if problems:
            raise RecordingRefused("Not saved: " + "; ".join(problems) + ".")

        def fetch(url: str) -> bytes:
            r = requests.get(f"{api}{url}", timeout=60)
            r.raise_for_status()
            return r.content

        stored_payload, images = demo_cache.embed_images(payload, fetch)
    except (RecordingRefused, requests.RequestException) as exc:
        print(exc)
        return 1

    saved = demo_cache.save({
        "format": demo_cache.FORMAT_VERSION,
        "region_id": args.region,
        "intervention_text": text,
        "target_years": args.years,
        "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "recorded_from": {
            "generator_backend": health.get("generator_backend"),
            "planner_model": health.get("planner_model"),
            "run_id": payload.get("run_id"),
        },
        "events": events,
        "payload": stored_payload,
        "images": images,
    })
    saved_record = demo_cache.load(saved)
    print(f"\nSaved {saved} ({saved.stat().st_size / 1e6:.1f} MB, "
          f"{len(images)} images)")
    print(f"  approved {payload.get('is_approved')}, score "
          f"{payload.get('plausibility_score')}, "
          f"{payload.get('critic_iterations')} generator pass(es), "
          f"live run took {payload.get('execution_time_sec')} s; "
          f"replay takes ~{demo_cache.replay_duration(saved_record):.0f} s")
    return 0


def list_recordings() -> int:
    paths = sorted(settings.demo_cache_dir.glob("*.json"))
    if not paths:
        print(f"No recordings in {settings.demo_cache_dir}")
        return 0
    for path in paths:
        rec = demo_cache.load(path)
        if rec is None:
            print(f"  INVALID  {path.name}")
            continue
        p = rec["payload"]
        print(f"  {rec['region_id']:12s} score {p.get('plausibility_score'):>5}"
              f"  passes {p.get('critic_iterations')}  "
              f"{rec['recorded_from'].get('generator_backend'):6s} "
              f"{rec['recorded_at']}  {rec['intervention_text'][:70]!r}")
    print(f"\nDEMO_MODE is currently {'ON' if settings.demo_mode else 'off'} "
          f"in this environment's settings.")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--region", help="catalogue region id, e.g. kadapa")
    what = parser.add_mutually_exclusive_group()
    what.add_argument("--preset", help="preset id from the UI: checkdams, "
                                       "afforestation, contourbunding")
    what.add_argument("--prompt", help="free intervention text")
    parser.add_argument("--years", type=int, default=5,
                        help="target years (the UI sends 5)")
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--force", action="store_true",
                        help="replace an existing recording")
    parser.add_argument("--allow-stub", action="store_true")
    parser.add_argument("--allow-unapproved", action="store_true")
    parser.add_argument("--list", action="store_true",
                        help="list recordings and exit")
    args = parser.parse_args(argv)

    if args.list:
        return list_recordings()
    if not args.region or not (args.preset or args.prompt):
        parser.error("--region and one of --preset / --prompt are required")
    return record(args)


if __name__ == "__main__":
    sys.exit(main())
