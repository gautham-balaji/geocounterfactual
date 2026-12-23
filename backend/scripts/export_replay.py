"""Copy recorded runs into the front end, so it can replay them with no server.

    python -m backend.scripts.export_replay

Reads every recording that cache_demo_run.py made in backend/static/demo_cache/.
Writes one folder per run to public/replay/, holding its events, its result and
its pictures exactly as recorded, and lists them in src/data/recordings.json.
`npm run build:replay` builds the version that uses them.
"""

from __future__ import annotations

import base64
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "backend" / "static" / "demo_cache"
PICTURES = ROOT / "public" / "replay"
INDEX = ROOT / "src" / "data" / "recordings.json"

TITLES = {
    "d6a0b5cf": "Three check-dams",
    "041ac86a": "A 120-hectare forest",
}


def main() -> None:
    shutil.rmtree(PICTURES, ignore_errors=True)
    index = []
    for path in SOURCE.glob("*.json"):
        record = json.loads(path.read_text(encoding="utf-8"))
        payload = record["payload"]
        run_id = payload["run_id"]
        folder = PICTURES / run_id
        folder.mkdir(parents=True)
        for name, data in record["images"].items():
            (folder / name).write_bytes(base64.b64decode(data))
        run = {"events": record["events"], "payload": payload}
        (folder / "run.json").write_text(json.dumps(run), encoding="utf-8")
        index.append({
            "id": run_id,
            "region_id": record["region_id"],
            "title": TITLES.get(path.stem.rsplit("__", 1)[-1], record["intervention_text"]),
            "text": record["intervention_text"],
            "recorded_at": record["recorded_at"],
            "seconds": round(payload["execution_time_sec"]),
            "passes": payload["critic_iterations"],
            "approved": payload["is_approved"],
        })
    index.sort(key=lambda run: run["recorded_at"])
    INDEX.write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
    print(f"Exported {len(index)} runs to {PICTURES.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
