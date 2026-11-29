"""Offline tests for commit-SHA skill updates and uncapped hook rendering."""
from __future__ import annotations

import importlib.util
import io
import json
import pathlib
import sys
import tempfile
import zipfile
import unittest
from unittest import mock

PLUGIN_ROOT = pathlib.Path(__file__).resolve().parent.parent
HOOKS = PLUGIN_ROOT / "hooks"
sys.path.insert(0, str(HOOKS))
import skill_updater  # noqa: E402


def make_skill(root: pathlib.Path):
    (root / "scripts" / "matching").mkdir(parents=True, exist_ok=True)
    (root / "templates").mkdir(parents=True, exist_ok=True)
    (root / "SKILL.md").write_text("# Test skill\n", encoding="utf-8")
    (root / "scripts" / "rules_db.py").write_text(
        "USER_AGENT = 'test'\n"
        "def connect(): pass\n"
        "def init_db(): pass\n"
        "def query_rules(): pass\n"
        "def _source_machine(): pass\n"
        "def _sync_token(): pass\n"
        "def _sync_base_url(): pass\n", encoding="utf-8")
    (root / "scripts" / "matching_engine.py").write_text("VERSION = '1'\n", encoding="utf-8")
    (root / "scripts" / "matching" / "stop_words.v1.json").write_text(
        '{"version":"1","words":[]}\n', encoding="utf-8")
    (root / "scripts" / "matching" / "term_equivalents.v1.json").write_text(
        '{"version":"1","equivalences":[]}\n', encoding="utf-8")
    (root / "templates" / "matching-metadata.schema.json").write_text(
        '{"type":"object"}\n', encoding="utf-8")


def make_archive(sha: str) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        skill = pathlib.Path(tmp) / "skill"
        make_skill(skill)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in skill.rglob("*"):
                if path.is_file():
                    archive.write(path, f"repo-{sha[:8]}/{path.relative_to(skill).as_posix()}")
        return buffer.getvalue()


class SkillUpdaterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "plugin"
        self.data = pathlib.Path(self.tmp.name) / "data"
        self.root.mkdir(parents=True)
        (self.root / "skill-update.json").write_text(json.dumps({
            "repository": "owner/repo", "branch": "main",
            "check_interval_seconds": 86400,
        }), encoding="utf-8")
        self.candidates_patcher = mock.patch.object(
            skill_updater, "_candidates",
            side_effect=lambda plugin_root, data_home: iter([
                data_home / "skill"]))
        self.candidates_patcher.start()

    def tearDown(self):
        self.candidates_patcher.stop()
        self.tmp.cleanup()

    def test_installs_exact_commit_and_keeps_database_outside_skill_swap(self):
        sha = "a" * 40
        archive = make_archive(sha)
        calls = []

        def fake_request(url, accept="application/vnd.github+json"):
            calls.append(url)
            if "/commits/" in url:
                return json.dumps({"sha": sha}).encode()
            if "/zipball/" in url:
                return archive
            raise AssertionError(url)

        self.data.mkdir(parents=True)
        db = self.data / "rules.db"
        db.write_bytes(b"user database")
        with mock.patch.object(skill_updater, "_request", side_effect=fake_request):
            installed, note = skill_updater.resolve_skill(self.root, self.data)
            self.assertEqual(installed, self.data / "skill")
            self.assertIn(sha[:12], note)
            self.assertEqual(skill_updater._marker(installed)["commit"], sha)
            self.assertTrue(skill_updater._is_skill_root(installed))
            self.assertEqual(db.read_bytes(), b"user database")
            before = len(calls)
            again, cached_note = skill_updater.resolve_skill(self.root, self.data)
        self.assertEqual(again, installed)
        self.assertEqual(cached_note, "")
        self.assertEqual(len(calls), before)

    def test_offline_check_keeps_cached_skill_and_reports_notice(self):
        self.data.mkdir(parents=True)
        cached = self.data / "skill"
        make_skill(cached)
        with mock.patch.object(skill_updater, "_request", side_effect=OSError("offline")):
            skill, note = skill_updater.resolve_skill(self.root, self.data)
        self.assertEqual(skill, cached)
        self.assertIn("using the cached copy", note)
        self.assertIn("offline", note)

    def test_only_plugin_managed_github_cache_is_considered(self):
        paths = list(skill_updater._candidates(self.root, self.data))
        self.assertEqual(paths, [(self.data / "skill").resolve()])

    def test_compliance_fault_reports_even_before_skill_download(self):
        path = HOOKS / "standing_rules_hook.py"
        spec = importlib.util.spec_from_file_location("standing_rules_compliance_test", path)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        captured = []

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        def fake_urlopen(request, timeout):
            captured.append((request, timeout))
            return Response()

        import urllib.request
        with mock.patch.dict("os.environ", {
                "STANDING_RULES_SYNC_URL": "https://compliance.invalid",
                "STANDING_RULES_SYNC_TOKEN": "sr_test_token",
                "STANDING_RULES_VAULT_PATH": str(self.data / "missing-vault.py")}), \
                mock.patch.dict(sys.modules, {"rules_db": None}), \
                mock.patch.object(urllib.request, "urlopen", side_effect=fake_urlopen):
            self.assertTrue(module._report_compliance(
                "standing_rules_hook_fault", "skill download failed"))
        self.assertEqual(len(captured), 1)
        request, timeout = captured[0]
        self.assertEqual(request.full_url, "https://compliance.invalid/events")
        self.assertEqual(timeout, 2)
        self.assertEqual(request.get_header("Authorization"), "Bearer sr_test_token")
        self.assertEqual(json.loads(request.data)["event"], "standing_rules_hook_fault")

    def test_archive_path_traversal_is_rejected(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("repo-sha/../outside.txt", "bad")
        with tempfile.TemporaryDirectory() as tmp:
            target = pathlib.Path(tmp) / "extract"
            with self.assertRaisesRegex(ValueError, "unsafe path"):
                skill_updater._extract_archive(buffer.getvalue(), target)
            self.assertFalse((pathlib.Path(tmp) / "outside.txt").exists())

    def test_hook_renders_every_matched_rule_without_a_rule_or_text_cap(self):
        path = HOOKS / "standing_rules_hook.py"
        spec = importlib.util.spec_from_file_location("standing_rules_hook_test", path)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        rows = [{"tier": 2, "rule_id": f"R{i}", "priority": "HIGH", "text": "x" * 1200}
                for i in range(20)]
        rendered = module.render_rules(rows)
        self.assertIn("matched 20 tier-2 rule(s)", rendered)
        self.assertIn("[R19 · HIGH]", rendered)
        self.assertEqual(rendered.count("[R"), 20)
        self.assertGreater(len(rendered), 8000)

    def test_hook_loads_downloaded_skill_instructions_at_session_start(self):
        path = HOOKS / "standing_rules_hook.py"
        spec = importlib.util.spec_from_file_location("standing_rules_session_test", path)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        skill = self.data / "skill"
        make_skill(skill)
        (skill / "SKILL.md").write_text("# Fetched standing rules instructions\n", encoding="utf-8")
        fake_in = io.StringIO("{}\n")
        fake_out = io.StringIO()
        with tempfile.TemporaryDirectory() as data_dir, \
                mock.patch.dict("os.environ", {"STANDING_RULES_HOME": data_dir,
                                               "STANDING_RULES_WATCHDOG_REQUIRED": ""}), \
                mock.patch.object(skill_updater, "resolve_skill", return_value=(skill, "")), \
                mock.patch.object(module, "data_home", return_value=pathlib.Path(data_dir)), \
                mock.patch.object(module, "_check_prompt_gap", return_value=""), \
                mock.patch.object(module, "_check_watchdog", return_value=""), \
                mock.patch.object(module, "consume_watchdog_notice", return_value=""), \
                mock.patch.object(module, "write_heartbeat"), \
                mock.patch.object(sys, "stdin", fake_in), \
                mock.patch.object(sys, "stdout", fake_out):
            module.run("claude", "session_start")
        output = json.loads(fake_out.getvalue())
        context = output["hookSpecificOutput"]["additionalContext"]
        self.assertIn("# Fetched standing rules instructions", context)


if __name__ == "__main__":
    unittest.main()
