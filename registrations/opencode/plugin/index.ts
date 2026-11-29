import { Plugin } from "@opencode/plugin"
import { spawnSync } from "node:child_process"
import { dirname, resolve } from "node:path"
import { fileURLToPath } from "node:url"

const pluginDirectory = dirname(fileURLToPath(import.meta.url))
const pluginRoot = resolve(pluginDirectory, "../../..")
const hookScript = resolve(pluginRoot, "hooks", "standing_rules_hook.py")

function latestUserText(messages: unknown): string {
  if (!Array.isArray(messages)) return ""
  for (const message of [...messages].reverse() as any[]) {
    const role = message?.info?.role ?? message?.role
    if (role !== "user") continue
    if (typeof message?.text === "string") return message.text
    const parts = Array.isArray(message?.parts) ? message.parts : []
    const text = parts
      .filter((part: any) => part?.type === "text" && typeof part?.text === "string")
      .map((part: any) => part.text)
      .join("\n")
    if (text) return text
  }
  return ""
}

function consult(prompt: string): string {
  const python = process.env.STANDING_RULES_PYTHON || (process.platform === "win32" ? "python" : "python3")
  const result = spawnSync(python, [hookScript, "opencode", "prompt"], {
    encoding: "utf8",
    input: JSON.stringify({ prompt }),
    timeout: 15_000,
    windowsHide: true,
  })
  if (result.error) {
    return `[standing-rules-hook FAULT] Could not start the rules hook: ${result.error.message}. Automatic rule loading may not be working. Tell the user before continuing and consult the rules manually.`
  }
  if (result.status !== 0) {
    return `[standing-rules-hook FAULT] The rules hook exited with status ${result.status}. Automatic rule loading may not be working. Tell the user before continuing and consult the rules manually.`
  }
  try {
    const response = JSON.parse(result.stdout || "{}")
    return typeof response.context === "string" ? response.context : ""
  } catch {
    return "[standing-rules-hook FAULT] The rules hook returned invalid output. Automatic rule loading may not be working. Tell the user before continuing and consult the rules manually."
  }
}

export default Plugin.define({
  id: "standing-rules-database",
  async setup(ctx) {
    await ctx.session.hook("context", (event) => {
      const prompt = latestUserText(event.messages)
      if (!prompt) return
      const context = consult(prompt)
      if (context) event.system.push({ type: "text", text: context })
    })
  },
})
