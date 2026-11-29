# Standing Rules Database Plugin

This package uses the Agent Plugins open standard to help ensure relevant rules load automatically. It replaces the standalone standing-rules skill operationally. The plugin source is [standing-rules-database-plugin](https://github.com/NMBR5sgit/standing-rules-database-plugin); it supplies hooks and setup logic, and fetches the skill only from [standing-rules-database-skill](https://github.com/NMBR5sgit/standing-rules-database-skill). The adapters query matching rules before model requests where a client exposes a supported prompt hook. The plugin does not reuse skill copies from other agent folders or bundle the skill. Rules remain local; the package does not ship a `rules.db` or any of the author's rules.

The hook loads the fetched `SKILL.md` into context at session start for instructions such as rule creation and migration. The per-prompt hook then queries and injects the matching rules. The plugin-managed cache is only the local runtime copy of the GitHub source; it is not an independent skill installation.

The matcher uses a small, curated equivalence vocabulary, not a general thesaurus. Add terms when user feedback or labelled examples justify them; classify ambiguous pairs and test both a matching and a non-matching case. Contextual equivalents remain limited to their subject area, and plural handling stays in normalization.

GitHub is the skill's source of truth. On first use and then at most once per day, the updater checks the repository's head commit SHA, downloads that exact commit when needed, validates the required files and Python syntax, and atomically updates the plugin-managed runtime cache at `STANDING_RULES_HOME/skill`. The SHA is the update version, so routine skill changes do not require manually maintained version numbers. The updater never replaces `rules.db`. A cached copy can be used when GitHub is temporarily unavailable; if the skill has never been downloaded, the hook warns the user that rule loading is unavailable.

## Compatibility matrix

This matrix evaluates what the **current package integration** does, not just what a host API might allow. Blocking a request is evaluated for transparency but is **not required**: the intended behavior on a detected failure is to warn the user and continue. Core compatibility requires a pre-request hook, reliable context injection on a successful lookup, and a registration that persists. **Unverified** means documentation or runtime validation is insufficient; an undocumented capability is never counted as present.

| Agent/client | Hook support | Before request | Injects matches | Blocks on lookup failure? (not required) | Warns on detected failure | Compliance events when configured | Persists across restart | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| [Claude Code](https://docs.anthropic.com/en/docs/claude-code/hooks) | Yes | Yes | Yes, on successful lookup | No — warns and continues by design | Yes — warning context; user-facing report relies on the agent | Yes, if `STANDING_RULES_SYNC_URL` is set | Yes — plugin registration | **Unverified** — no end-to-end host test |
| [OpenAI Codex](https://developers.openai.com/plugins/build/plugins) | Yes | Yes | Yes, on successful lookup | No — warns and continues by design | Yes — warning context; user-facing report relies on the agent | Yes, if `STANDING_RULES_SYNC_URL` is set | Yes — plugin registration | **Unverified** — no end-to-end host test |
| [GitHub Copilot](https://docs.github.com/en/copilot/customizing-copilot/extending-copilot-chat-with-hooks) | Yes | Yes | Yes, on successful transformation | No — warns and continues by design | Yes — warning context; user-facing report relies on the agent | Yes, if `STANDING_RULES_SYNC_URL` is set | Yes — plugin hook configuration | **Unverified** — no end-to-end host test |
| [Gemini CLI](https://geminicli.com/docs/hooks/reference/) | Yes | Yes | Yes, on successful lookup | No — warns and continues by design | Yes — warning context; user-facing report relies on the agent | Yes, if `STANDING_RULES_SYNC_URL` is set | Yes — settings registration | **Unverified** — no end-to-end host test |
| [Kiro](https://kiro.dev/docs/hooks/) | Yes | Yes | Yes, on successful lookup | No — warns and continues by design | Yes — warning context; user-facing report relies on the agent | Yes, if `STANDING_RULES_SYNC_URL` is set | Yes — hook configuration | **Unverified** — no end-to-end host test |
| Hermes Agent | Yes | Yes | Yes, on successful lookup | No — warns and continues by design | Yes — warning context; user-facing report relies on the agent | Yes, if `STANDING_RULES_SYNC_URL` is set | Yes — user hook configuration | **Unverified** — no end-to-end host test |
| [OpenCode](https://opencode.ai/docs/plugins/) | Yes | Yes | Yes, on successful lookup | No — warns and continues by design | Yes — warning context; user-facing report relies on the agent | Yes, if `STANDING_RULES_SYNC_URL` is set | Yes — plugin configuration | **Unverified** — no end-to-end host test |
| [Cline](https://docs.cline.bot/sdk/plugins) | Yes | Yes | Yes, on successful lookup | No — warns and continues by design | Yes — warning context; user-facing report relies on the agent | Yes, if `STANDING_RULES_SYNC_URL` is set | Yes — installed plugin | **Unverified** — no end-to-end host test |
| [Devin CLI / Devin Local](https://docs.devin.ai/cli/extensibility/hooks/lifecycle-hooks) | Yes, local | Yes | Yes, on successful lookup | No — warns and continues by design | Yes — warning context; user-facing report relies on the agent | Yes, if `STANDING_RULES_SYNC_URL` is set | Yes — local plugin install | **Unverified** — no end-to-end host test |
| [Cursor](https://cursor.com/docs/hooks) | Yes | Yes | **No** | Yes, but it blocks every prompt regardless of lookup | Incompatibility is shown to the user if the hook runs | Yes, if `STANDING_RULES_SYNC_URL` is set | Yes, if installed | **Incompatible** — cannot inject matched rules |
| Zed | **Unverified** | Unverified | Unverified | Unverified | No adapter | No adapter | No adapter | **Unverified** |
| Aider | **Unverified** | Unverified | Unverified | Unverified | No adapter | No adapter | No adapter | **Unverified** |
| Continue | **Unverified** | Unverified | Unverified | Unverified | No adapter | No adapter | No adapter | **Unverified** |
| Other clients not listed | **Unverified** | Unverified | Unverified | Unverified | Unverified | Unverified | Unverified | **Unverified** |

For supported hooks, database/configuration errors are caught by the shared adapter, logged, and returned as warning context. This asks the agent to tell the user; it is not a direct UI notification in most clients. A hook process that does not run cannot warn from inside that hook. The independent watchdog can detect a stale prompt heartbeat if it is scheduled; its default stale threshold is 36 hours, and the next running hook can also report the gap.

When `STANDING_RULES_SYNC_URL` is configured, each successful prompt lookup also sends `standing_rules_hook_consultation_succeeded`, including the client name and number of matched tier-2 rules. The event has a timestamp and machine identifier, but no prompt or rule text. It confirms the hook completed the lookup and prepared context; it cannot prove the client accepted that context. Compliance can group events by machine and client and calculate the age of the last successful lookup. A long gap means “no successful consultation recorded”; the agent may simply have been idle, so the gap alone does not prove a hook crashed. To alert after a chosen period, the compliance service must accept this event and apply its own stale-consultation threshold. Fault, stale-heartbeat, recovery, and blocked-Cursor events are also sent when detected.

No host integration has been end-to-end tested, so no listed integration is marked **Compatible** yet. To move a row to Compatible, validate the hook event, pre-request timing, context injection, failure warning path, compliance failure reporting when configured, and persistence across restart. Blocking remains an informational capability, not a requirement.

There is no supported “skill only” tier. A client must have a registered hook that performs the query and injects its results on each prompt. The [Agent Plugins standard](https://agent-plugins.org/) packages portable skills and MCP servers, not portable lifecycle hooks.

Cursor has a separate install-time limitation: it supports the root Agent Plugin manifest, and its documented `beforeSubmitPrompt` hook can only continue or block with a user message; it cannot inject matched rules. Cursor does not document a pre-install compatibility gate, so the warning and prompt block cannot prevent the installation itself. The manifest warns against installing; if installed anyway, the hook blocks every prompt and shows the incompatibility message.

## Install and initialize

Hooks and the updater are bundled in this directory; the skill is fetched from GitHub on first use into the plugin-managed cache under `STANDING_RULES_HOME/skill`. The updater checks again after the configured interval (default: 24 hours). Internet access is needed for first install and refresh. A valid cached copy remains usable if a later check fails. Use the matrix to distinguish documented adapter support from end-to-end verified compatibility. Other clients use their registration file in `registrations/` once their integration is validated.

The plugin keeps writable data outside its install folder so updates do not replace the database. By default, it uses `~/.standing-rules-database/` on all platforms. Set `STANDING_RULES_HOME` to change the location.

Set `STANDING_RULES_SKILL_REPOSITORY` or `STANDING_RULES_SKILL_BRANCH` to override the GitHub source; defaults are `NMBR5sgit/standing-rules-database-skill` and `main`. The plugin records the fetched commit SHA locally and does not depend on a manually bumped semantic version.

To keep using an existing local rules database, set `STANDING_RULES_HOME` to the directory that contains `rules.db`. The plugin points the GitHub-fetched engine at that database; it does not copy or overwrite it. For a new database, initialize it with:

```text
python "<STANDING_RULES_HOME>/skill/scripts/rules_db.py" init
```

Use the fetched skill's `scripts/` commands from `STANDING_RULES_HOME/skill`. Run `scan_candidates.py` against your own memory or instruction files, review the proposed JSON, and activate only the rules you approve. No rule is imported automatically.

## Hook health and alerts

The prompt hook refreshes `standing_rules_prompt.heartbeat` for each prompt it handles. Hook errors are written to the rotating `standing_rules_hook.log` and returned to supported clients as `[standing-rules-hook FAULT]`; the agent instructions tell it to inform the user before continuing and to run the manual query. The database CLI also warns when the prompt heartbeat is missing or older than the configured stale limit.

For an independent check while the agent is closed, schedule `hooks/standing_rules_watchdog.py` in the operating system to run every five minutes. It refreshes only `standing_rules_watchdog.heartbeat`, checks the prompt-hook heartbeat, writes a notice for the next agent session, and prints a warning when the hook has not run. It never refreshes the prompt-hook heartbeat or pretends a client hook ran. Its default stale limit is 36 hours. Set `STANDING_RULES_HOOK_STALE_SECONDS` to another value in seconds if needed. A shorter limit also treats a long idle period as stale because prompt hooks run only when a prompt is submitted.

If the watchdog is scheduled, set `STANDING_RULES_WATCHDOG_REQUIRED=1` and run it every five minutes. The prompt hook then warns if the watchdog heartbeat is missing or more than 15 minutes old. The watchdog detects a stopped prompt hook, and the prompt hook detects a stopped watchdog. If both are stopped, no local process remains to report the outage.

When `STANDING_RULES_SYNC_URL` is set, detected hook faults, stale heartbeats, recovery events, and blocked Cursor attempts are posted to `<STANDING_RULES_SYNC_URL>/events` using the existing sync token when available. Events contain a component name, status/detail, timestamp, and existing machine identifier; they do not contain the submitted prompt or rule text. With the variable unset, no compliance network request is made, but user notices and local logging still work.

The independent watchdog writes alerts to stdout and the local log. If it runs as a scheduled background task, configure the scheduler to capture its output or rely on `standing_rules_hook_notice.txt`; the next supported client hook passes that notice to the agent so it can tell the user. A fully disabled plugin cannot inject a notice until some client hook or manual CLI query runs again.

## Manual and client-specific setup

Client-specific examples and templates are in [`registrations/README.md`](registrations/README.md). Replace `<PLUGIN_ROOT>` with the installed plugin directory in Gemini, Kiro, and Hermes templates. Do not copy secrets into those files.

## Optional compliance reporting

Set `STANDING_RULES_SYNC_URL` to the compliance service's base URL and configure its token as for the existing engine. The reporter appends `/events`; do not include `/events` in the base URL. Reports are best-effort and never block rule lookup. The service must accept the `standing_rules_hook_*` event names to surface them in its compliance view.

## Package contents

- `plugin.json` — portable Agent Plugins manifest and Codex hook extension. Its description warns Cursor users not to install.
- `skill-update.json` and `hooks/skill_updater.py` — commit-SHA version check and atomic GitHub skill install/update with an offline fallback.
- `package.json` — Cline package registration.
- `hooks/skill_updater.py` — fetches and updates the skill from the configured GitHub source by exact commit SHA.
- `hooks/` — Claude Code hook adapter and independent scheduled watchdog.
- `hooks.json` and `.devin-plugin/plugin.json` — Devin CLI / Devin Local hook adapter, restricted to local clients with access to the local database.
- `codex-hooks/hooks.json` — Codex hook registration.
- `com.github.copilot/hooks/hooks.json` — GitHub Copilot hook registration.
- `cursor-hooks/hooks.json` and `.cursor-plugin/plugin.json` — incompatibility warning and fail-closed prompt block if installed in Cursor.
- `registrations/` — Gemini, Hermes, Kiro, OpenCode, and Cline adapters and setup templates.
- `.claude-plugin/plugin.json` — Claude Code plugin manifest.

The plugin requires Python 3 and uses only the Python standard library for its hook adapter and database engine. Review hook code and grant client hook permissions before enabling it.
