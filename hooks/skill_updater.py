"""Install/update the rule skill from its exact GitHub commit, with offline fallback."""
from __future__ import annotations

import ast
import datetime as dt
import io
import json
import os
import pathlib
import re
import shutil
import stat
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

USER_AGENT = "StandingRulesPlugin/1.1 (+https://github.com/NMBR5sgit/standing-rules-database-plugin)"
MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
MAX_FILE_BYTES = 8 * 1024 * 1024
REQUIRED_FILES = (
    "SKILL.md", "scripts/rules_db.py", "scripts/matching_engine.py",
    "scripts/matching/stop_words.v1.json",
    "scripts/matching/term_equivalents.v1.json",
    "templates/matching-metadata.schema.json",
)
REQUIRED_FUNCTIONS = {"connect", "init_db", "query_rules", "_source_machine",
                      "_sync_token", "_sync_base_url"}


def _read_json(path: pathlib.Path, default):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else default
    except (OSError, ValueError, TypeError):
        return default


def _write_json_atomic(path: pathlib.Path, value: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def _is_skill_root(path: pathlib.Path) -> bool:
    try:
        if not path.is_dir() or not all((path / name).is_file() for name in REQUIRED_FILES):
            return False
        scripts = path / "scripts"
        for name in ("rules_db.py", "matching_engine.py"):
            ast.parse((scripts / name).read_text(encoding="utf-8"), filename=name)
        tree = ast.parse((scripts / "rules_db.py").read_text(encoding="utf-8"))
        functions = {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
        assigns = {target.id for node in tree.body if isinstance(node, ast.Assign)
                   for target in node.targets if isinstance(target, ast.Name)}
        return REQUIRED_FUNCTIONS.issubset(functions) and "USER_AGENT" in assigns
    except (OSError, SyntaxError, UnicodeError):
        return False


def _candidates(plugin_root: pathlib.Path, data_home: pathlib.Path):
    """Only use the plugin-managed cache populated from the configured repo."""
    yield (data_home / "skill").resolve()


def _marker(path: pathlib.Path):
    return _read_json(path / ".standing-rules-source.json", {})


def _request(url: str, accept="application/vnd.github+json") -> bytes:
    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": accept,
        "X-GitHub-Api-Version": "2022-11-28",
    })
    with urllib.request.urlopen(request, timeout=4) as response:
        return response.read(MAX_ARCHIVE_BYTES + 1)


def _repo_config(plugin_root: pathlib.Path):
    config = _read_json(plugin_root / "skill-update.json", {})
    repository = os.environ.get("STANDING_RULES_SKILL_REPOSITORY") or config.get("repository")
    branch = os.environ.get("STANDING_RULES_SKILL_BRANCH") or config.get("branch", "main")
    if not isinstance(repository, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ValueError("skill-update.json must name a GitHub owner/repository")
    if not isinstance(branch, str) or not re.fullmatch(r"[A-Za-z0-9_./-]+", branch):
        raise ValueError("skill branch contains unsupported characters")
    return repository, branch, max(60, int(config.get("check_interval_seconds", 86400)))


def _remote_commit(repository: str, branch: str) -> str:
    owner, repo = repository.split("/", 1)
    ref = urllib.parse.quote(branch, safe="")
    url = f"https://api.github.com/repos/{owner}/{repo}/commits/{ref}"
    body = json.loads(_request(url).decode("utf-8"))
    sha = str(body.get("sha", ""))
    if not re.fullmatch(r"[0-9a-fA-F]{40}", sha):
        raise ValueError("GitHub did not return a full commit SHA")
    return sha.lower()


def _extract_archive(data: bytes, destination: pathlib.Path):
    if len(data) > MAX_ARCHIVE_BYTES:
        raise ValueError("skill archive exceeds the 32 MiB safety limit")
    destination.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        members = archive.infolist()
        roots = {pathlib.PurePosixPath(i.filename).parts[0] for i in members if i.filename}
        if len(roots) != 1:
            raise ValueError("GitHub archive has an unexpected root layout")
        root = next(iter(roots))
        for info in members:
            if info.is_dir():
                continue
            pure = pathlib.PurePosixPath(info.filename)
            if not pure.parts or pure.parts[0] != root or ".." in pure.parts or pure.is_absolute():
                raise ValueError("GitHub archive contains an unsafe path")
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise ValueError("GitHub archive contains a symbolic link")
            relative = pathlib.PurePosixPath(*pure.parts[1:])
            if not relative.parts:
                continue
            if relative.parts[0] not in {"scripts", "templates"} and len(relative.parts) != 1:
                continue
            if len(relative.parts) == 1 and relative.name not in {
                    "SKILL.md", "README.md", "SECURITY.md", "LICENSE", "HOOK-CONTRACT.md",
                    "IMPROVEMENTS-BRIEF.md"}:
                continue
            if info.file_size > MAX_FILE_BYTES:
                raise ValueError(f"archive file is too large: {relative.as_posix()}")
            target = destination.joinpath(*relative.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(info))


def _install_commit(plugin_root: pathlib.Path, data_home: pathlib.Path,
                    repository: str, branch: str, sha: str) -> tuple[pathlib.Path, str]:
    owner, repo = repository.split("/", 1)
    url = f"https://api.github.com/repos/{owner}/{repo}/zipball/{sha}"
    archive = _request(url, "application/vnd.github+json")
    if len(archive) > MAX_ARCHIVE_BYTES:
        raise ValueError("skill archive exceeds the 32 MiB safety limit")
    data_home.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="standing-rules-skill-", dir=str(data_home)) as temp_dir:
        staging = pathlib.Path(temp_dir) / "skill"
        _extract_archive(archive, staging)
        if not _is_skill_root(staging):
            raise ValueError("downloaded skill is incomplete or incompatible with this plugin")
        marker = {"repository": repository, "branch": branch, "commit": sha,
                  "installed_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
        _write_json_atomic(staging / ".standing-rules-source.json", marker)
        target = data_home / "skill"
        backup = data_home / ".skill-previous"
        if target.exists():
            if backup.exists():
                shutil.rmtree(backup)
            target.replace(backup)
        try:
            staging.replace(target)
        except Exception:
            if backup.exists() and not target.exists():
                backup.replace(target)
            raise
        if backup.exists():
            shutil.rmtree(backup)
    return target, sha


def _resolve_skill_locked(plugin_root: pathlib.Path, data_home: pathlib.Path):
    """Return (usable skill root, user-visible status note). Never blocks lookup on update failure."""
    candidates = [path for path in _candidates(plugin_root, data_home) if _is_skill_root(path)]
    current_path = candidates[0] if candidates else None
    state_path = data_home / "skill_update_state.json"
    state = _read_json(state_path, {})
    now_ts = dt.datetime.now(dt.timezone.utc).timestamp()
    interval = 86400
    try:
        repository, branch, interval = _repo_config(plugin_root)
    except Exception as exc:
        return current_path, f"[standing-rules skill update check unavailable: {exc}]" if current_path else None

    # A successful check is cached. The first hook invocation after the TTL
    # checks GitHub once, then all prompts use the cached code for that day.
    checked_at = float(state.get("checked_at_epoch", 0) or 0)
    if (current_path and state.get("repository") == repository
            and now_ts - checked_at < interval):
        active = data_home / "skill"
        if _is_skill_root(active):
            return active, ""

    try:
        sha = _remote_commit(repository, branch)
        marker = _marker(current_path) if current_path else {}
        if current_path and marker.get("repository") == repository and marker.get("commit", "").lower() == sha:
            _write_json_atomic(state_path, {"repository": repository, "branch": branch,
                                            "commit": sha, "active_path": str(current_path),
                                            "checked_at_epoch": now_ts})
            return current_path, ""
        installed, installed_sha = _install_commit(plugin_root, data_home, repository, branch, sha)
        _write_json_atomic(state_path, {"repository": repository, "branch": branch,
                                        "commit": installed_sha, "active_path": str(installed),
                                        "checked_at_epoch": now_ts})
        prefix = "installed" if current_path is None else "updated"
        return installed, f"[standing-rules skill {prefix} from GitHub at commit {sha[:12]}]"
    except Exception as exc:
        if current_path:
            _write_json_atomic(state_path, {"repository": repository, "branch": branch,
                                            "commit": _marker(current_path).get("commit"),
                                            "active_path": str(current_path),
                                            "checked_at_epoch": now_ts,
                                            "last_error": str(exc)[:300]})
            return current_path, (f"[standing-rules skill update check failed; using the cached copy. "
                                  f"The latest version was not confirmed: {type(exc).__name__}: {exc}]")
        return None, f"[standing-rules skill unavailable: could not install from GitHub: {type(exc).__name__}: {exc}]"


def resolve_skill(plugin_root: pathlib.Path, data_home: pathlib.Path):
    """Serialize startup checks so concurrent hook processes cannot race updates."""
    data_home.mkdir(parents=True, exist_ok=True)
    lock = data_home / ".skill-update.lock"
    deadline = time.monotonic() + 12
    owned = False
    while not owned:
        try:
            lock.mkdir()
            owned = True
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > 120:
                    lock.rmdir()
                    continue
            except OSError:
                pass
            if time.monotonic() >= deadline:
                candidates = [p for p in _candidates(plugin_root, data_home) if _is_skill_root(p)]
                current = candidates[0] if candidates else None
                note = "[standing-rules skill update is still running; using the cached copy]"
                return current, note if current else "[standing-rules skill update is still running]"
            time.sleep(0.1)
    try:
        return _resolve_skill_locked(plugin_root, data_home)
    finally:
        try:
            lock.rmdir()
        except OSError:
            pass
