# Client registrations

This folder contains setup fragments for clients that do not discover their registration from the package manifest.

These are hook registrations, not compatibility certifications. The root README matrix marks them **Unverified** until the hook, injection, warning, optional compliance reporting, and persistence behavior have been validated in the target client. A failed consultation is intended to warn and continue; it does not block the request. When `STANDING_RULES_SYNC_URL` is configured, successful lookups report the client and matched-rule count so compliance can track the last successful consultation.

## Gemini CLI

Merge `gemini/settings.fragment.json` into the Gemini CLI hook settings file. Replace `<PLUGIN_ROOT>` with this package's absolute install path. The `BeforeAgent` hook queries the submitted prompt; `SessionStart` reports health. Gemini CLI extension hook settings may sanitize environment variables, so explicitly allowlist any `STANDING_RULES_*` variables needed by your database or compliance setup.

## Kiro IDE

Copy `kiro/standing-rules-database.json` into Kiro's hook configuration and replace `<PLUGIN_ROOT>`. It registers `PromptSubmit` and `SessionStart` command hooks. Kiro supplies the current prompt in `USER_PROMPT` to command hooks and consumes the command's stdout as context.

## Hermes Agent

Merge `hermes/config.yaml` into `~/.hermes/config.yaml` and replace `<PLUGIN_ROOT>`. Hermes asks for approval the first time a hook event and command pair runs. Approve the `pre_llm_call` hook to enable automatic rule loading.

## OpenCode

Add the absolute path to `registrations/opencode/plugin` to the `plugins` array in `opencode.json` or `opencode.jsonc`:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "plugins": ["<ABSOLUTE_PACKAGE_ROOT>/registrations/opencode/plugin"]
}
```

OpenCode resolves configured local plugin directories from the config file. The plugin runs the shared Python adapter before model requests and appends the matched rules to system context.

## Cline

Install the package root with `cline plugin install <package-root>` or install this repository with `cline plugin install --git <repository-url>`. The root `package.json` registers `registrations/cline/plugin.ts`; the hook downloads the skill from GitHub into the managed cache on first use and loads its instructions at session start. Set `STANDING_RULES_PYTHON` if the Python 3 command is not named `python` on your system.

## Devin CLI / Devin Local

Install this package locally with `devin plugins install --local <package-root>`. The root `hooks.json` registers `UserPromptSubmit` and `SessionStart`; `.devin-plugin/plugin.json` limits loading to local clients because the database is stored on the local machine. Devin's plugin hooks are best-effort and fail open at the host level, so keep the independent scheduled watchdog enabled for outage detection.

## Cursor

Cursor is **not compatible** with automatic standing-rule loading. Do not install this package in Cursor. Cursor supports the root Agent Plugins manifest but its documented plugin format has no install-time compatibility gate. If someone installs it anyway, the included `beforeSubmitPrompt` hook fails closed, displays the incompatibility message, and blocks the prompt before it is sent to the model.

## Clients without a supported prompt hook

Do not install the skill by itself and treat that as plugin support. If a client cannot run a verified hook that queries and injects rules before each model request, it is **not compatible** with this plugin. The manual database query is only an outage-recovery procedure for a client that normally has automatic hooks; it is not a supported substitute for a missing hook.
