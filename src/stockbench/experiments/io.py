
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def event(log_directory, event_name, **fields):
    with (Path(log_directory) / "events.jsonl").open("a", encoding="utf-8") as stream:
        print(
            json.dumps(
                {"utc": datetime.now(timezone.utc).isoformat(), "event": event_name, **fields},
                ensure_ascii=False,
            ),
            file=stream,
            flush=True,
        )
        os.fsync(stream.fileno())
