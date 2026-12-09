from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

GENESIS_HASH = "0" * 64


def _event_hash(event_without_hash: dict[str, Any]) -> str:
    canonical = json.dumps(event_without_hash, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class AuditTrail:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.sequence = 0
        self.last_hash = GENESIS_HASH
        if path.exists():
            lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip() != ""]
            if len(lines) > 0:
                last_event = json.loads(lines[-1])
                self.sequence = last_event["sequence"]
                self.last_hash = last_event["hash"]

    def append(self, event_type: str, step_id: str | None = None, data: dict[str, Any] | None = None) -> dict[str, Any]:
        self.sequence += 1
        event: dict[str, Any] = {
            "sequence": self.sequence,
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "type": event_type,
            "step": step_id,
            "data": data if data is not None else {},
            "previousHash": self.last_hash,
        }
        event["hash"] = _event_hash(event)
        self.last_hash = event["hash"]
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event) + "\n")
        return event


def read_events(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip() != ""]


def verify_chain(events: list[dict[str, Any]], head_hash: str | None = None) -> bool:
    """True when no event was changed. With the head hash a finished run saved, also true only if none was cut off the end."""
    previous_hash = GENESIS_HASH
    for event in events:
        claimed_hash = event.get("hash")
        body = {key: value for key, value in event.items() if key != "hash"}
        if body.get("previousHash") != previous_hash:
            return False
        if _event_hash(body) != claimed_hash:
            return False
        previous_hash = claimed_hash
    return head_hash is None or previous_hash == head_hash
