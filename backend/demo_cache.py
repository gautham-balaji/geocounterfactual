"""Recorded runs, replayed for a live demo (DEMO_MODE).

A panel demo cannot depend on Gemini quota, an ngrok tunnel and a Colab T4
all answering at the same minute. backend/scripts/cache_demo_run.py records
a real run through the API -- every streamed event, the final payload and
the PNGs it points to -- into one self-contained JSON file. With
settings.demo_mode on, a request for the same (region, intervention text)
is answered from that file: the recorded node events are streamed back at
a fixed per-agent pace, so the rail, the terminal and the critic verdicts
animate as they do live, and the payload ends the stream.

Nothing in a replay is synthesised. The logs, verdicts, scores and images
are the recorded run's own; only the timing between events is paced, and
the payload says so (`demo_replay`), with the run's real execution time
left in `execution_time_sec`.

Record format (FORMAT_VERSION 1):
    region_id, intervention_text, target_years, recorded_at, recorded_from
    events   [{"event": "start" | "node", "data": {...}, "t": seconds}]
    payload  the `complete` payload, image URLs rewritten to "{run}/<file>"
    images   {"<file>": base64 PNG}
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import random
import re
import time
import uuid
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Dict, Optional

from backend.config import settings

logger = logging.getLogger(__name__)

FORMAT_VERSION = 1
RUN_PLACEHOLDER = "{run}"

# How long each agent appears to run in a replay. The generator dominates a
# live run and the planner waits on an LLM, so they are the slow ones here
# too; the replay of a two-pass run takes about 20 s.
NODE_DELAYS_S = {
    "input_handler": 1.5,
    "planner": 2.0,
    "dynamics": 1.5,
    "generator": 5.0,
    "critic": 2.0,
}
DEFAULT_DELAY_S = 1.5
JITTER = 0.15          # +-15%, so repeated passes do not tick like a metronome


def normalize_prompt(text: str) -> str:
    """Case, spacing and a trailing full stop do not make a different run."""
    return re.sub(r"\s+", " ", text or "").strip().rstrip(".").strip().lower()


def cache_key(region_id: str, intervention_text: str) -> str:
    norm = normalize_prompt(intervention_text)
    slug = re.sub(r"[^a-z0-9]+", "-", norm).strip("-")[:48].strip("-")
    digest = hashlib.sha1(f"{region_id}\n{norm}".encode()).hexdigest()[:8]
    return f"{region_id}__{slug}__{digest}"


def cache_path(region_id: str, intervention_text: str) -> Path:
    return settings.demo_cache_dir / f"{cache_key(region_id, intervention_text)}.json"


def load(path: Path) -> Optional[Dict[str, Any]]:
    """A record, or None if the file is missing, unreadable or malformed."""
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        logger.warning("Demo cache %s is unreadable (%s); ignoring it",
                       path.name, exc)
        return None
    if (record.get("format") != FORMAT_VERSION
            or not isinstance(record.get("events"), list)
            or not isinstance(record.get("payload"), dict)
            or not isinstance(record.get("images"), dict)):
        logger.warning("Demo cache %s is not a format-%d record; ignoring it",
                       path.name, FORMAT_VERSION)
        return None
    return record


def find(region_id: str, intervention_text: str,
         target_years: int) -> Optional[Path]:
    """The recording for this request, if demo mode should replay one."""
    if not settings.demo_mode:
        return None
    path = cache_path(region_id, intervention_text)
    record = load(path)
    if record is None:
        logger.info("DEMO_MODE: no recording for (%s, %r); running live",
                    region_id, intervention_text[:60])
        return None
    # The key is a hash, so confirm the record really is this request.
    if (record.get("region_id") != region_id
            or normalize_prompt(record.get("intervention_text", ""))
            != normalize_prompt(intervention_text)):
        logger.warning("Demo cache %s does not match its key; running live",
                       path.name)
        return None
    if int(record.get("target_years", target_years)) != int(target_years):
        logger.info("DEMO_MODE: %s was recorded for %s years, not %s; "
                    "running live", path.name, record.get("target_years"),
                    target_years)
        return None
    return path


def save(record: Dict[str, Any]) -> Path:
    """Write atomically: a half-written file must never be replayed."""
    path = cache_path(record["region_id"], record["intervention_text"])
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record), encoding="utf-8")
    tmp.replace(path)
    return path


# --------------------------------------------------------------------------
# Image URLs <-> embedded files
# --------------------------------------------------------------------------

def _rewrite_strings(obj: Any, fn: Callable[[str], str]) -> Any:
    if isinstance(obj, dict):
        return {k: _rewrite_strings(v, fn) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_rewrite_strings(v, fn) for v in obj]
    if isinstance(obj, str):
        return fn(obj)
    return obj


def embed_images(payload: Dict[str, Any],
                 fetch: Callable[[str], bytes]) -> tuple:
    """Return (payload with run URLs as "{run}/<file>", {file: base64}).

    `fetch(url)` returns the bytes behind a /static/runs/... URL. Each file
    is fetched and stored once, though the payload names several of them
    twice (the spec 7.1 flat aliases).
    """
    prefix = f"/static/runs/{payload['run_id']}/"
    images: Dict[str, str] = {}

    def swap(value: str) -> str:
        if not value.startswith(prefix):
            return value
        name = value[len(prefix):]
        if "/" in name or not name.endswith(".png"):
            raise ValueError(f"Unexpected run artefact URL: {value}")
        if name not in images:
            images[name] = base64.b64encode(fetch(value)).decode("ascii")
        return f"{RUN_PLACEHOLDER}/{name}"

    return _rewrite_strings(payload, swap), images


def materialise(record: Dict[str, Any]) -> Dict[str, Any]:
    """Write the recorded PNGs as a fresh run and return its payload.

    A fresh run_id per replay, like a live run: the frontend keys some
    state on it, and the files land where live runs do, under the same
    pruning.
    """
    run_id = uuid.uuid4().hex[:12]
    out_dir = settings.static_dir / "runs" / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, b64 in record["images"].items():
        if "/" in name or "\\" in name or not name.endswith(".png"):
            raise ValueError(f"Refusing demo cache image name {name!r}")
        (out_dir / name).write_bytes(base64.b64decode(b64))

    base_url = f"/static/runs/{run_id}"
    payload = _rewrite_strings(
        record["payload"],
        lambda s: (base_url + s[len(RUN_PLACEHOLDER):]
                   if s.startswith(RUN_PLACEHOLDER + "/") else s))
    payload["run_id"] = run_id
    payload["demo_replay"] = {"recorded_at": record.get("recorded_at"),
                              "recorded_from": record.get("recorded_from")}
    return payload


# --------------------------------------------------------------------------
# Replay
# --------------------------------------------------------------------------

def node_delay(node: Optional[str]) -> float:
    base = NODE_DELAYS_S.get(node or "", DEFAULT_DELAY_S)
    return base * random.uniform(1 - JITTER, 1 + JITTER)


def replay_duration(record: Dict[str, Any]) -> float:
    """Nominal (jitter-free) length of a replay, in seconds."""
    return sum(NODE_DELAYS_S.get(e["data"].get("node"), DEFAULT_DELAY_S)
               for e in record["events"] if e.get("event") == "node")


async def replay_events(record: Dict[str, Any]) -> AsyncIterator[Dict[str, str]]:
    """The recorded `start` and `node` SSE events, paced.

    A node event is sent once its node has "run": `start` names the first
    node immediately, and each node's completion follows its delay, which
    is exactly the order and meaning of the live stream. The caller ends
    the stream with `complete` and the materialise()d payload.
    """
    for event in record["events"]:
        if event.get("event") == "node":
            await asyncio.sleep(node_delay(event["data"].get("node")))
        yield {"event": event["event"], "data": json.dumps(event["data"])}


def replay_blocking(record: Dict[str, Any]) -> Dict[str, Any]:
    """The synchronous endpoint's replay: the same pacing, then the payload."""
    time.sleep(sum(node_delay(e["data"].get("node"))
                   for e in record["events"] if e.get("event") == "node"))
    return materialise(record)
