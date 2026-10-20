"""Demo mode: a recorded run replays exactly, paced, and only when it should.

  * matching ignores case, spacing and a trailing full stop -- nothing else;
    another region, another horizon, or demo mode off means a live run;
  * a corrupted or half-written recording is ignored, never replayed;
  * the replayed stream carries the recorded events unchanged, then a
    payload whose images are written fresh under a new run id;
  * uploads are never replayed.

Offline and self-contained: the recording is fabricated in a temporary
static directory and the pacing is shortened, so no pipeline runs.

Run:  python -m backend.tests.test_demo_mode
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

from backend import demo_cache
from backend.config import settings

REGION = "kadapa"
TEXT = ("Build 3 series check-dams along the main dry stream bed in Kadapa "
        "to trap monsoon runoff and recharge shallow aquifers.")
PNG = b"\x89PNG\r\n\x1a\n" + b"fake image body"


def _fake_record(tmp_static: Path) -> Path:
    old = "0123456789ab"
    payload = {
        "status": "success", "run_id": old, "execution_time_sec": 182.4,
        "plausibility_score": 97.5, "is_approved": True,
        "imagery": {"optical": {"before": f"/static/runs/{old}/before_optical.png",
                                "after": f"/static/runs/{old}/after_optical.png"},
                    "after_optical_url": f"/static/runs/{old}/after_optical.png"},
        "overlays": {"footprint": f"/static/runs/{old}/ov_footprint.png"},
        "execution_logs": [{"agent": "Critic", "type": "success", "text": "ok"}],
    }
    fetched = []

    def fetch(url):
        fetched.append(url)
        return PNG + url.encode()

    stored, images = demo_cache.embed_images(payload, fetch)
    assert len(fetched) == 3, "each file fetched once despite the alias"
    assert stored["imagery"]["optical"]["after"] == "{run}/after_optical.png"
    events = [{"event": "start", "data": {"next": "input_handler", "pass": 0}, "t": 0}]
    for node, nxt in [("input_handler", "planner"), ("planner", "dynamics"),
                      ("dynamics", "generator"), ("generator", "critic"),
                      ("critic", "generator"), ("generator", "critic"),
                      ("critic", None)]:
        events.append({"event": "node", "t": 1.0,
                       "data": {"node": node, "next": nxt, "logs": []}})
    return demo_cache.save({
        "format": demo_cache.FORMAT_VERSION, "region_id": REGION,
        "intervention_text": TEXT, "target_years": 5,
        "recorded_at": "2026-10-21T00:00:00+00:00",
        "recorded_from": {"generator_backend": "remote", "run_id": old},
        "events": events, "payload": stored, "images": images})


class _Env:
    """Point settings at a temp static dir with demo mode on; undo on exit."""

    def __enter__(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="geocf_demo_test_"))
        self.saved = (settings.static_dir, settings.demo_mode,
                      dict(demo_cache.NODE_DELAYS_S), demo_cache.DEFAULT_DELAY_S)
        settings.static_dir = self.tmp
        settings.demo_mode = True
        settings.ensure_dirs()
        return self.tmp

    def __exit__(self, *exc):
        (settings.static_dir, settings.demo_mode, delays,
         demo_cache.DEFAULT_DELAY_S) = self.saved
        demo_cache.NODE_DELAYS_S.clear()
        demo_cache.NODE_DELAYS_S.update(delays)
        shutil.rmtree(self.tmp, ignore_errors=True)


def test_matching():
    with _Env() as tmp:
        path = _fake_record(tmp)
        messy = "  " + TEXT.upper().replace(" ", "   ").rstrip(".") + " "
        assert demo_cache.find(REGION, messy, 5) == path
        assert demo_cache.find("anantapur", TEXT, 5) is None
        assert demo_cache.find(REGION, TEXT + " Also dig ponds.", 5) is None
        assert demo_cache.find(REGION, TEXT, 10) is None
        settings.demo_mode = False
        assert demo_cache.find(REGION, TEXT, 5) is None
        settings.demo_mode = True

        path.write_text(path.read_text(encoding="utf-8")[:200], encoding="utf-8")
        assert demo_cache.find(REGION, TEXT, 5) is None, "truncated file replayed"
    print("  matching        : normalised text matches; other region, other "
          "text, other horizon, demo off, corrupted file -> live")


def test_materialise():
    with _Env() as tmp:
        record = demo_cache.load(_fake_record(tmp))
        a, b = demo_cache.materialise(record), demo_cache.materialise(record)
        assert a["run_id"] != b["run_id"] != "0123456789ab"
        after = a["imagery"]["optical"]["after"]
        assert after == f"/static/runs/{a['run_id']}/after_optical.png"
        assert a["imagery"]["after_optical_url"] == after
        assert "{run}" not in json.dumps(a)
        written = tmp / "runs" / a["run_id"] / "after_optical.png"
        assert written.read_bytes().startswith(PNG)
        assert a["execution_time_sec"] == 182.4, "real run time kept"
        assert a["demo_replay"]["recorded_from"]["generator_backend"] == "remote"

        record["images"]["../escape.png"] = record["images"]["after_optical.png"]
        try:
            demo_cache.materialise(record)
        except ValueError:
            pass
        else:
            raise AssertionError("path traversal in an image name accepted")
    print("  materialise     : fresh run id per replay, images written, URLs "
          "rewritten, unsafe names refused")


def test_pacing():
    with _Env() as tmp:
        record = demo_cache.load(_fake_record(tmp))
        # 1.5 + 2 + 1.5 + (5 + 2) * 2 passes
        assert abs(demo_cache.replay_duration(record) - 19.0) < 1e-9
        assert demo_cache.NODE_DELAYS_S["planner"] == 2.0
        assert demo_cache.NODE_DELAYS_S["generator"] == 5.0
        assert demo_cache.NODE_DELAYS_S["critic"] == 2.0
    print("  pacing          : planner 2 s, generator 5 s, critic 2 s; a "
          "two-pass replay is ~19 s")


def test_stream_replay():
    from fastapi.testclient import TestClient
    import backend.server as server

    with _Env() as tmp:
        record = demo_cache.load(_fake_record(tmp))
        for node in list(demo_cache.NODE_DELAYS_S):
            demo_cache.NODE_DELAYS_S[node] = 0.01
        client = TestClient(server.app)

        job = client.post("/api/simulate/async", json={
            "region_id": REGION, "intervention_text": TEXT}).json()["job_id"]
        events, payload = [], None
        with client.stream("GET", f"/api/stream/{job}") as resp:
            name = None
            for line in resp.iter_lines():
                if line.startswith("event:"):
                    name = line[6:].strip()
                elif line.startswith("data:"):
                    data = json.loads(line[5:].strip())
                    if name == "complete":
                        payload = data
                    else:
                        events.append({"event": name, "data": data})
        assert events == [{"event": e["event"], "data": e["data"]}
                          for e in record["events"]]
        assert payload["demo_replay"] and payload["plausibility_score"] == 97.5
        assert (tmp / "runs" / payload["run_id"] / "after_optical.png").exists()
        assert client.get(f"/api/result/{job}").json()["run_id"] == payload["run_id"]
        assert client.get(f"/api/stream/{job}").status_code == 409

        sync = client.post("/api/simulate", json={
            "region_id": REGION, "intervention_text": TEXT}).json()
        assert sync["demo_replay"] and sync["run_id"] != payload["run_id"]

        uploaded = server.SimulateRequest(region_id=REGION, intervention_text=TEXT,
                                          upload_id="0123456789ab")
        assert server._demo_recording(uploaded) is None
        assert client.get("/api/health").json()["demo_mode"] is True
    print(f"  stream replay   : {len(events)} recorded events streamed "
          f"unchanged, payload served, /api/result recovers it, sync path "
          f"replays, uploads never replayed")


def run() -> int:
    print("=" * 74)
    print("DEMO MODE: recorded runs replay exactly, and only when they should")
    print("=" * 74)
    test_matching()
    test_materialise()
    test_pacing()
    test_stream_replay()
    print("-" * 74)
    print("A replay is the recorded run, paced; anything else runs live.")
    return 0


if __name__ == "__main__":
    sys.exit(run())
