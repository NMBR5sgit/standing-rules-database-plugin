#!/usr/bin/env python3
"""Independent scheduled check for missed standing-rules hook heartbeats."""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import sys
import time
import traceback

PLUGIN_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "skills" / "standing-rules-database" / "scripts"))
DATA_HOME = pathlib.Path(os.environ.get("STANDING_RULES_HOME") or
                         (pathlib.Path.home() / ".standing-rules-database")).expanduser()
HOOK_HEARTBEAT = pathlib.Path(os.environ.get("STANDING_RULES_HOOK_HEARTBEAT") or
                              DATA_HOME / "standing_rules_prompt.heartbeat").expanduser()
WATCHDOG_HEARTBEAT = DATA_HOME / "standing_rules_watchdog.heartbeat"
STATE_PATH = DATA_HOME / "standing_rules_watchdog.state"
NOTICE_PATH = DATA_HOME / "standing_rules_hook_notice.txt"
LOG_PATH = DATA_HOME / "standing_rules_hook.log"
STALE_SECONDS = int(os.environ.get("STANDING_RULES_HOOK_STALE_SECONDS", 36 * 3600))


def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def log(message: str) -> None:
    DATA_HOME.mkdir(parents=True, exist_ok=True)
    if LOG_PATH.exists() and LOG_PATH.stat().st_size > 512_000:
        rotated = LOG_PATH.with_suffix(LOG_PATH.suffix + ".1")
        try:
            rotated.unlink()
        except FileNotFoundError:
            pass
        LOG_PATH.replace(rotated)
    with LOG_PATH.open("a", encoding="utf-8") as stream:
        stream.write(f"{now_iso()} {message}\n")


def compliance_event(event: str, age: int | None, detail: str) -> bool:
    if not os.environ.get("STANDING_RULES_SYNC_URL"):
        return False
    try:
        import rules_db
        import urllib.request

        payload = {
            "event": event,
            "rule_id": None,
            "data": {
                "component": "standing-rules-database",
                "heartbeat_age_seconds": age,
                "detail": detail[:500],
            },
            "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "source_machine": rules_db._source_machine(),
        }
        headers = {"Content-Type": "application/json", "User-Agent": rules_db.USER_AGENT}
        token = rules_db._sync_token()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(
            rules_db._sync_base_url() + "/events",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2):
            return True
    except Exception as exc:
        log(f"compliance notification failed: {type(exc).__name__}: {exc}")
        return False


def load_state() -> dict:
    try:
        value = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(value: dict) -> None:
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    tmp.replace(STATE_PATH)


def main() -> int:
    DATA_HOME.mkdir(parents=True, exist_ok=True)
    state = load_state()
    # Refresh the independent watchdog heartbeat before checking the plugin.
    WATCHDOG_HEARTBEAT.write_text(now_iso() + "\n", encoding="utf-8")
    age = None
    try:
        age = max(0, int(time.time() - HOOK_HEARTBEAT.stat().st_mtime))
    except OSError:
        pass
    unavailable = age is None or age >= STALE_SECONDS
    previous = state.get("status", "unknown")

    if unavailable:
        if age is None:
            summary = "No standing-rules hook heartbeat has been recorded. Automatic rule loading is unverified."
        else:
            summary = (f"The standing-rules hook heartbeat is {age / 3600:.1f} hours old. "
                       "Automatic rule loading may have stopped.")
        if previous != "unavailable":
            print(f"[standing-rules-hook FAULT] {summary} Tell the user before task work.")
            log(f"FAULT {summary}")
            NOTICE_PATH.write_text(
                f"[standing-rules-hook FAULT] {summary} Tell the user before task work and consult the rules manually.",
                encoding="utf-8",
            )
        remote_sent = bool(state.get("compliance_sent"))
        if os.environ.get("STANDING_RULES_SYNC_URL") and not remote_sent:
            remote_sent = compliance_event("standing_rules_hook_unavailable", age, summary)
        state = {"status": "unavailable", "detected_at": state.get("detected_at") or now_iso(),
                 "compliance_sent": remote_sent}
        save_state(state)
        return 1

    if previous == "unavailable":
        summary = f"The standing-rules hook heartbeat resumed after {age} seconds."
        print(f"[standing-rules-hook RECOVERED] {summary}")
        log(f"RECOVERED {summary}")
        NOTICE_PATH.write_text(
            f"[standing-rules-hook RECOVERED] {summary} Rules may not have been auto-loaded during the gap; tell the user and consult manually.",
            encoding="utf-8",
        )
        compliance_event("standing_rules_hook_recovered", age, summary)
    save_state({"status": "healthy", "last_checked_at": now_iso(), "compliance_sent": False})
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"[standing-rules-watchdog FAULT] {type(exc).__name__}: {exc}", file=sys.stderr)
        try:
            log(f"WATCHDOG FAULT {type(exc).__name__}: {exc}\n{traceback.format_exc()}")
        except Exception:
            pass
        compliance_event("standing_rules_watchdog_fault", None, f"{type(exc).__name__}: {exc}")
        sys.exit(1)
