#!/usr/bin/env python3
"""Per-turn standing-rules consult hook adapters for supported agent clients."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import pathlib
import platform
import sys
import subprocess
import time
import traceback

PLUGIN_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

DEFAULT_DATA_HOME = pathlib.Path.home() / ".standing-rules-database"
STALE_SECONDS = int(os.environ.get("STANDING_RULES_HOOK_STALE_SECONDS", 36 * 3600))


def data_home() -> pathlib.Path:
    return pathlib.Path(os.environ.get("STANDING_RULES_HOME") or DEFAULT_DATA_HOME).expanduser()


def heartbeat_path(mode: str = "prompt") -> pathlib.Path:
    default_name = "standing_rules_session.heartbeat" if mode == "session_start" else "standing_rules_prompt.heartbeat"
    if mode == "prompt":
        return pathlib.Path(os.environ.get("STANDING_RULES_HOOK_HEARTBEAT") or
                            data_home() / default_name).expanduser()
    return data_home() / default_name


def log_path() -> pathlib.Path:
    return data_home() / "standing_rules_hook.log"


def stamp() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def append_log(message: str, detail: str = "") -> None:
    try:
        home = data_home()
        home.mkdir(parents=True, exist_ok=True)
        path = log_path()
        if path.exists() and path.stat().st_size > 512_000:
            old = path.with_suffix(path.suffix + ".1")
            try:
                old.unlink()
            except FileNotFoundError:
                pass
            path.replace(old)
        with path.open("a", encoding="utf-8") as f:
            f.write(f"{stamp()} {message}\n")
            if detail:
                f.write(detail.rstrip() + "\n")
    except Exception:
        pass


def write_heartbeat(mode: str) -> None:
    home = data_home()
    home.mkdir(parents=True, exist_ok=True)
    path = heartbeat_path(mode)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(stamp() + "\n", encoding="utf-8")


def _report_compliance(event: str, detail: str, extra_data: dict | None = None) -> bool:
    if not os.environ.get("STANDING_RULES_SYNC_URL"):
        return False
    try:
        import urllib.request

        base_url = os.environ["STANDING_RULES_SYNC_URL"].rstrip("/")
        token = os.environ.get("STANDING_RULES_SYNC_TOKEN")
        source_machine = None
        user_agent = "StandingRulesPlugin/1.1"
        try:
            import rules_db
            base_url = rules_db._sync_base_url()
            token = rules_db._sync_token() or token
            source_machine = rules_db._source_machine()
            user_agent = rules_db.USER_AGENT
        except Exception:
            # A first-install GitHub failure occurs before the rules engine is
            # on sys.path. Preserve fault reporting through this tiny fallback.
            for suffix in ("/sync/pull", "/rules.json"):
                if base_url.endswith(suffix):
                    base_url = base_url[:-len(suffix)].rstrip("/")
            host = platform.node() or os.environ.get("COMPUTERNAME") or "unknown"
            source_machine = f"{host}-{hashlib.sha256(host.encode()).hexdigest()[:8]}"
            if not token:
                vault = pathlib.Path(os.environ.get("STANDING_RULES_VAULT_PATH") or
                                     pathlib.Path.home() / ".secrets" / "vault.py")
                if vault.is_file():
                    try:
                        result = subprocess.run(
                            [sys.executable, str(vault), "get", "standing_rules_sync_token"],
                            capture_output=True, text=True, timeout=5)
                        value = (result.stdout or "").strip()
                        if result.returncode == 0 and value.startswith("sr_"):
                            token = value
                    except Exception:
                        pass

        event_data = {"component": "standing-rules-database", "detail": detail[:500]}
        if extra_data:
            event_data.update(extra_data)
        payload = {
            "event": event,
            "rule_id": None,
            "data": event_data,
            "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "source_machine": source_machine,
        }
        headers = {"Content-Type": "application/json", "User-Agent": user_agent}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(
            base_url + "/events",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2):
            return True
    except Exception as exc:
        append_log(f"compliance notification failed: {type(exc).__name__}: {exc}")
        return False


def consume_watchdog_notice() -> str:
    path = data_home() / "standing_rules_hook_notice.txt"
    try:
        note = path.read_text(encoding="utf-8").strip()
        path.unlink()
        return note
    except FileNotFoundError:
        return ""


def _message_text(value) -> str:
    """Coerce a hook message field to text. Handles a plain string or a
    multimodal list of parts (each part may carry a 'text' entry)."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return " ".join(
            part.get("text", "") for part in value
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        ).strip()
    return ""


def extract_message(payload: dict, client: str, mode: str) -> str:
    if mode == "prompt":
        if client == "copilot":
            return str(payload.get("transformedPrompt") or payload.get("prompt") or "")
        if client == "kiro":
            return str(os.environ.get("USER_PROMPT") or payload.get("prompt") or "")
        if client == "hermes":
            extra = payload.get("extra") or {}
            return (_message_text(extra.get("user_message"))
                    or _message_text(payload.get("user_message"))
                    or _message_text(payload.get("prompt")))
        return (_message_text(payload.get("prompt"))
                or _message_text(payload.get("extra", {}).get("user_message")))
    if mode == "session_start":
        return str(payload.get("initialPrompt") or payload.get("initial_prompt") or
                   payload.get("prompt") or payload.get("extra", {}).get("user_message") or "")
    return ""


def render_rules(rows: list) -> str:
    all_tier2 = [r for r in rows if int(r["tier"]) == 2]
    lines = [f"[standing-rules auto-consult · matched {len(all_tier2)} tier-2 rule(s)]"]
    for row in all_tier2:
        line = f"[{row['rule_id']} · {row['priority']}] {row['text']}"
        lines.append(line)
    return "\n".join(lines) if all_tier2 else ""


def load_skill_instructions(skill_root: pathlib.Path) -> str:
    """Load the GitHub-fetched skill text for hosts that lack dynamic skills."""
    text = (skill_root / "SKILL.md").read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError("the fetched standing-rules SKILL.md is empty")
    return "[standing-rules skill instructions]\n" + text


def format_output(client: str, mode: str, context: str, payload: dict) -> dict:
    if not context:
        return {}
    if client in {"claude", "codex", "devin"}:
        event = "SessionStart" if mode == "session_start" else "UserPromptSubmit"
        return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": context}}
    if client == "gemini":
        event = "SessionStart" if mode == "session_start" else "BeforeAgent"
        return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": context}}
    if client == "kiro":
        return {"_stdout_text": context}
    if client == "copilot":
        if mode == "prompt":
            original = str(payload.get("transformedPrompt") or payload.get("prompt") or "")
            joined = f"{original}\n\n{context}" if original else context
            return {"modifiedTransformedPrompt": joined}
        return {"additionalContext": context}
    if client == "hermes":
        return {"context": context}
    return {"context": context}


def emit(client: str, mode: str, context: str, payload: dict) -> None:
    if client == "kiro":
        if context:
            sys.stdout.write(context + "\n")
        return
    result = format_output(client, mode, context, payload)
    sys.stdout.write(json.dumps(result, ensure_ascii=False) + "\n")


def _check_prompt_gap(previous_mtime: float | None, mode: str) -> str:
    if previous_mtime is None:
        return ""
    elapsed = max(0, int(time.time() - previous_mtime))
    if elapsed < STALE_SECONDS:
        return ""
    hours = elapsed / 3600
    if mode == "prompt":
        message = (f"[standing-rules-hook RECOVERED] No prompt-hook heartbeat was "
                   f"recorded for {hours:.1f} hours. A real client prompt hook has "
                   "run again, but rules may not have been auto-loaded during the "
                   "gap. Tell the user and consult the rules manually before continuing.")
        _report_compliance("standing_rules_hook_recovered", f"Prompt hook resumed after {elapsed} seconds.")
    else:
        message = (f"[standing-rules-hook FAULT] No prompt-hook heartbeat was "
                   f"recorded for {hours:.1f} hours. This session-start check does "
                   "not prove the per-turn hook is running. The gap may be ordinary "
                   "inactivity; rule loading is unverified. Tell the user and use "
                   "the manual query until a prompt-hook heartbeat is recorded.")
        _report_compliance("standing_rules_hook_unavailable", f"Prompt heartbeat is {elapsed} seconds old at session start.")
    return message


def _check_watchdog() -> str:
    if os.environ.get("STANDING_RULES_WATCHDOG_REQUIRED", "").lower() not in {"1", "true", "yes"}:
        return ""
    path = data_home() / "standing_rules_watchdog.heartbeat"
    try:
        age = max(0, int(time.time() - path.stat().st_mtime))
    except OSError:
        age = None
    limit = int(os.environ.get("STANDING_RULES_WATCHDOG_STALE_SECONDS", 15 * 60))
    if age is not None and age < limit:
        return ""
    detail = "not found" if age is None else f"{age} seconds old"
    message = (f"[standing-rules-hook FAULT] The independent watchdog heartbeat is "
               f"{detail}. Hook health is not being independently monitored. "
               "Tell the user and check the scheduled watchdog.")
    append_log(message)
    _report_compliance("standing_rules_watchdog_unavailable", message)
    return message


def run(client: str, mode: str) -> None:
    if client == "cursor":
        message = (
            "NOT COMPATIBLE: Standing Rules Database cannot load matched rules on every Cursor prompt. "
            "Do not use this plugin in Cursor; remove it and use a supported client. "
            "This prompt was blocked and was not sent to the model."
        )
        append_log("INCOMPATIBLE Cursor prompt blocked")
        _report_compliance("standing_rules_cursor_incompatible", message)
        sys.stdout.write(json.dumps({"continue": False, "user_message": message}) + "\n")
        return

    payload: dict = {}
    context_parts: list[str] = []
    previous_mtime = None
    try:
        from skill_updater import resolve_skill
        skill_root, update_notice = resolve_skill(PLUGIN_ROOT, data_home())
        if update_notice:
            context_parts.append(update_notice)
        if not skill_root:
            raise FileNotFoundError("the standing-rules skill could not be fetched from GitHub and no managed cache is available")
        if mode == "session_start":
            context_parts.append(load_skill_instructions(skill_root))
        os.environ.setdefault("STANDING_RULES_HOME", str(data_home()))
        scripts_path = str((skill_root / "scripts").resolve())
        if scripts_path in sys.path:
            sys.path.remove(scripts_path)
        sys.path.insert(0, scripts_path)

        hb = heartbeat_path("prompt")
        try:
            previous_mtime = hb.stat().st_mtime
        except OSError:
            pass
        raw = sys.stdin.read()
        try:
            payload = json.loads(raw) if raw.strip() else {}
            if not isinstance(payload, dict):
                raise ValueError("hook input must be a JSON object")
        except Exception as exc:
            raise ValueError(f"could not parse hook input: {exc}") from exc

        gap_notice = _check_prompt_gap(previous_mtime, mode)
        if gap_notice:
            context_parts.append(gap_notice)
        watchdog_notice = _check_watchdog()
        if watchdog_notice:
            context_parts.append(watchdog_notice)
        notice = consume_watchdog_notice()
        if notice:
            context_parts.append(notice)

        if mode in {"prompt", "session_start"}:
            message = extract_message(payload, client, mode)
            if mode == "prompt" and not message:
                raise ValueError("the hook payload did not contain the submitted prompt")
            if message:
                if not (data_home() / "rules.db").is_file():
                    raise FileNotFoundError(
                        f"rules database is not initialized at {data_home() / 'rules.db'}; run scripts/rules_db.py init"
                    )
                import sqlite3
                import rules_db
                con = sqlite3.connect(rules_db.DB_PATH, timeout=2)
                con.row_factory = sqlite3.Row
                try:
                    rules_db.init_db(con)
                    rows = rules_db.query_rules(con, message)
                    migration = rules_db.matching_status(con)
                finally:
                    con.close()
                matched_count = sum(1 for row in rows if int(row["tier"]) == 2)
                rules_context = render_rules(rows)
                if rules_context:
                    context_parts.append(rules_context)
                if migration.get("status") != "complete":
                    context_parts.append(
                        "[standing-rules migration pending] "
                        f"{migration.get('pending_rules', 0)} rule(s) await AI matching metadata; "
                        f"{migration.get('failed_rules', 0)} conversion(s) need retry. "
                        "Existing rules remain available through compatibility matching. "
                        "When this agent can perform structured AI ingestion, resume in batches "
                        "with rules_db.py matching export/apply before task work; otherwise tell "
                        "the user matching is still using the compatibility path."
                    )
                # NOTE: the engine now matches per rule in production (validated
                # metadata -> structured matcher; otherwise strict compatibility
                # matching). The labeled shadow corpus approval is reporting-only
                # and must not gate or warn about which matcher runs.
                _report_compliance(
                    "standing_rules_hook_consultation_succeeded",
                    "Prompt hook completed a rules lookup.",
                    {"client": client, "matched_rule_count": matched_count,
                     "matching_migration_status": migration.get("status"),
                     "matching_migration_pending": migration.get("pending_rules", 0),
                     "matching_rollout_status": migration.get("rollout_status"),
                     "matching_rollout_corpus_sha256": migration.get("rollout_corpus_sha256")},
                )
    except Exception as exc:
        detail = traceback.format_exc()
        message = (f"[standing-rules-hook FAULT] {type(exc).__name__}: {exc}. "
                   "Automatic rule loading may not be working. Tell the user "
                   "before doing task work, then consult the rules manually.")
        context_parts.append(message)
        append_log(f"FAULT {type(exc).__name__}: {exc}", detail)
        _report_compliance("standing_rules_hook_fault", f"{type(exc).__name__}: {exc}")
        print(message, file=sys.stderr)
    finally:
        try:
            write_heartbeat(mode)
        except Exception as exc:
            message = (f"[standing-rules-hook FAULT] Cannot write heartbeat: "
                       f"{type(exc).__name__}: {exc}. Tell the user that hook "
                       "health cannot be confirmed.")
            context_parts.append(message)
            append_log(message, traceback.format_exc())
            _report_compliance("standing_rules_hook_fault", message)
            print(message, file=sys.stderr)
    emit(client, mode, "\n\n".join(context_parts), payload)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("usage: standing_rules_hook.py <claude|cline|codex|copilot|cursor|gemini|hermes|kiro|opencode> <prompt|session_start>", file=sys.stderr)
        sys.exit(0)
    run(sys.argv[1], sys.argv[2])
