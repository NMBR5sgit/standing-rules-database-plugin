import { type AgentPlugin } from "@cline/sdk"
import { spawnSync } from "node:child_process"
import { resolve } from "node:path"
import { fileURLToPath } from "node:url"

const pluginRoot = resolve(fileURLToPath(new URL("../..", import.meta.url)))
const hookScript = resolve(pluginRoot, "hooks", "standing_rules_hook.py")

function latestUserText(messages: unknown): string {
  if (!Array.isArray(messages)) return ""
  for (const message of [...messages].reverse() as any[]) {
    if (message?.role !== "user") continue
    if (typeof message?.text === "string") return message.text
    if (typeof message?.content === "string") return message.content
    if (Array.isArray(message?.content)) {
      const text = message.content
        .filter((part: any) => part?.type === "text" && typeof part?.text === "string")
        .map((part: any) => part.text)
        .join("\n")
      if (text) return text
    }
  }
  return ""
}

function consult(prompt: string): string {
  const python = process.env.STANDING_RULES_PYTHON || (process.platform === "win32" ? "python" : "python3")
  const result = spawnSync(python, [hookScript, "cline", "prompt"], {
    encoding: "utf8",
    input: JSON.stringify({ prompt }),
    timeout: 2600,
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

const plugin: AgentPlugin = {
  name: "standing-rules-database",
  manifest: { capabilities: ["hooks"] },
  hooks: {
    beforeModel(context: any) {
      const messages = context?.request?.messages
      const prompt = latestUserText(messages)
      if (!prompt) return
      const ruleContext = consult(prompt)
      if (!ruleContext) return
      return {
        messages: [
          ...messages,
          { role: "system", content: [{ type: "text", text: ruleContext }] },
        ],
      }
    },
  },
}

export default plugin
