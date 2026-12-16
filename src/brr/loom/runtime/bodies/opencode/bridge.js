// brnrd bridge for OpenCode v2 (pinned to v2.5.1).
// Installed by bodies/opencode/run as <XDG_CONFIG_HOME>/opencode/plugins/brnrd.js.
// It translates OpenCode's v2 plugin hooks into the loom jack's Claude-shaped
// hook protocol and back. No @opencode/plugin import: Plugin.define is the
// identity function, and this file stays loadable by plain node for replay tests.
import { spawn } from "node:child_process"
import { appendFileSync, existsSync, readFileSync } from "node:fs"

export const TOOL_MAP = {
  shell: "Bash",
  read: "Read",
  write: "Write",
  edit: "Edit",
  patch: "apply_patch",
  glob: "Glob",
  grep: "Grep",
}

export const START_TIMEOUT_MS = 60000
export const PRE_TIMEOUT_MS = 60000
export const POST_TIMEOUT_MS = 60000

export function toClaudeInput(tool, input) {
  if (!Object.prototype.hasOwnProperty.call(TOOL_MAP, tool)) return null
  const i = input && typeof input === "object" ? input : {}
  switch (tool) {
    case "shell": {
      const out = { command: i.command }
      if (i.timeout !== undefined) out.timeout = i.timeout
      return out
    }
    case "read": {
      const out = { file_path: i.path }
      if (i.offset !== undefined) out.offset = i.offset
      if (i.limit !== undefined) out.limit = i.limit
      return out
    }
    case "write":
      return { file_path: i.path, content: i.content }
    case "edit": {
      const out = { file_path: i.path, old_string: i.oldString, new_string: i.newString }
      if (i.replaceAll !== undefined) out.replace_all = i.replaceAll
      return out
    }
    case "patch":
      return { patchText: i.patchText }
    case "glob": {
      const out = { pattern: i.pattern }
      if (i.path !== undefined) out.path = i.path
      return out
    }
    case "grep": {
      const out = { pattern: i.pattern }
      if (i.path !== undefined) out.path = i.path
      if (i.include !== undefined) out.include = i.include
      return out
    }
    default:
      return null
  }
}

export function fromClaudeInput(tool, updated, original) {
  const u = updated && typeof updated === "object" ? updated : {}
  const i = original && typeof original === "object" ? { ...original } : {}
  switch (tool) {
    case "shell":
      if (typeof u.command === "string") i.command = u.command
      if (u.timeout !== undefined) i.timeout = u.timeout
      break
    case "read":
      if (typeof u.file_path === "string") i.path = u.file_path
      if (u.offset !== undefined) i.offset = u.offset
      if (u.limit !== undefined) i.limit = u.limit
      break
    case "write":
      if (typeof u.file_path === "string") i.path = u.file_path
      if (u.content !== undefined) i.content = u.content
      break
    case "edit":
      if (typeof u.file_path === "string") i.path = u.file_path
      if (u.old_string !== undefined) i.oldString = u.old_string
      if (u.new_string !== undefined) i.newString = u.new_string
      if (u.replace_all !== undefined) i.replaceAll = u.replace_all
      break
    case "patch":
      if (u.patchText !== undefined) i.patchText = u.patchText
      break
    case "glob":
      if (u.pattern !== undefined) i.pattern = u.pattern
      if (u.path !== undefined) i.path = u.path
      break
    case "grep":
      if (u.pattern !== undefined) i.pattern = u.pattern
      if (u.path !== undefined) i.path = u.path
      if (u.include !== undefined) i.include = u.include
      break
  }
  return i
}

export function resultText(result) {
  if (result === undefined || result === null) return ""
  if (typeof result === "string") return result
  if (typeof result.content === "string") return result.content
  if (Array.isArray(result.content)) {
    return result.content
      .map((part) => (part && typeof part.text === "string" ? part.text : ""))
      .filter(Boolean)
      .join("\n")
  }
  if (result.output !== undefined && typeof result.output === "object" && typeof result.output.output === "string") {
    return result.output.output
  }
  return ""
}

export function toolResponse(tool, result) {
  if (tool === "shell") {
    const out = result && typeof result.output === "object" && result.output !== null ? result.output : undefined
    const text = out && typeof out.output === "string" ? out.output : resultText(result)
    const response = { stdout: text, stderr: "" }
    if (out && typeof out.exitCode === "number") response.exit_code = out.exitCode
    return response
  }
  return resultText(result)
}

export function startMessage(core, boundary) {
  return [core, boundary].filter((s) => typeof s === "string" && s.length).join("\n\n")
}

function countOccurrences(text, needle) {
  if (!needle || typeof text !== "string") return 0
  return text.split(needle).length - 1
}

export function captureSystem(event, core, boundary, path) {
  if (!path) return
  try {
    const parts = (event.system || []).map((part, index) => {
      const text = typeof part?.text === "string" ? part.text : ""
      const instructions = part?.metadata?.experimental?.instructions
      return {
        index,
        type: part?.type,
        chars: text.length,
        head: text.slice(0, 160),
        core_matches: countOccurrences(text, core),
        boundary_matches: countOccurrences(text, boundary),
        instruction_sources: Array.isArray(instructions) ? instructions.map((item) => item && item.key) : undefined,
      }
    })
    appendFileSync(path, JSON.stringify({ sessionID: event.sessionID, system_parts: parts }) + "\n")
  } catch {}
}

export function coreText(env = process.env) {
  const path = env.BRNRD_CORE
  if (!path || !existsSync(path)) return ""
  try {
    return readFileSync(path, "utf8")
  } catch {
    return ""
  }
}

export function basePayload(sessionID, cwd) {
  return { session_id: sessionID || "", transcript_path: "", cwd: cwd || "" }
}

export function startPayload(sessionID, cwd) {
  return { hook_event_name: "SessionStart", ...basePayload(sessionID, cwd) }
}

export function prePayload(sessionID, cwd, toolName, callID, toolInput) {
  return {
    hook_event_name: "PreToolUse",
    ...basePayload(sessionID, cwd),
    tool_name: toolName,
    tool_use_id: callID || "",
    tool_input: toolInput,
  }
}

export function postPayload(sessionID, cwd, toolName, callID, toolInput, response) {
  return {
    hook_event_name: "PostToolUse",
    ...basePayload(sessionID, cwd),
    tool_name: toolName,
    tool_use_id: callID || "",
    tool_input: toolInput,
    tool_response: response,
  }
}

export function failurePayload(sessionID, cwd, toolName, callID, toolInput, message) {
  return {
    hook_event_name: "PostToolUseFailure",
    ...basePayload(sessionID, cwd),
    tool_name: toolName,
    tool_use_id: callID || "",
    tool_input: toolInput,
    error: message || "",
    tool_response: { stdout: "", stderr: message || "" },
  }
}

export function stopPayload(sessionID, cwd, stopHookActive) {
  return {
    hook_event_name: "Stop",
    ...basePayload(sessionID, cwd),
    stop_hook_active: Boolean(stopHookActive),
  }
}

export function parseReply(stdout) {
  const text = (stdout || "").trim()
  if (!text) return {}
  const parsed = JSON.parse(text)
  return parsed && typeof parsed === "object" ? parsed : {}
}

export function preDecision(reply) {
  const spec = reply && reply.hookSpecificOutput && typeof reply.hookSpecificOutput === "object" ? reply.hookSpecificOutput : {}
  if (spec.permissionDecision === "deny") {
    return { deny: typeof spec.permissionDecisionReason === "string" && spec.permissionDecisionReason ? spec.permissionDecisionReason : "Denied by brnrd" }
  }
  const out = {}
  if (spec.updatedInput && typeof spec.updatedInput === "object") out.updatedInput = spec.updatedInput
  if (typeof spec.additionalContext === "string" && spec.additionalContext) out.note = spec.additionalContext
  return out
}

export function postContext(reply) {
  const spec = reply && reply.hookSpecificOutput && typeof reply.hookSpecificOutput === "object" ? reply.hookSpecificOutput : {}
  return typeof spec.additionalContext === "string" ? spec.additionalContext : ""
}

export function stopDecision(reply) {
  if (reply && reply.decision === "block" && typeof reply.reason === "string" && reply.reason) return reply.reason
  return ""
}

export function runJack(event, payload, timeoutMs, env = process.env) {
  return new Promise((resolve) => {
    const jack = env.BRNRD_JACK
    if (!jack) {
      resolve({ ok: false, stdout: "", stderr: "BRNRD_JACK is not set", code: null })
      return
    }
    let child
    try {
      child = spawn(jack, ["--event", event], { stdio: ["pipe", "pipe", "pipe"], env })
    } catch (err) {
      resolve({ ok: false, stdout: "", stderr: String(err), code: null })
      return
    }
    let stdout = ""
    let stderr = ""
    let settled = false
    const finish = (res) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      resolve(res)
    }
    const timer = setTimeout(() => {
      try {
        child.kill("SIGKILL")
      } catch {}
      finish({ ok: false, stdout, stderr: stderr + "\njack timed out", code: null, timedOut: true })
    }, timeoutMs)
    child.stdout.on("data", (data) => {
      stdout += data.toString()
    })
    child.stderr.on("data", (data) => {
      stderr += data.toString()
    })
    child.on("error", (err) => finish({ ok: false, stdout, stderr: String(err), code: null }))
    child.on("close", (code) => finish({ ok: code === 0, stdout, stderr, code }))
    try {
      child.stdin.end(JSON.stringify(payload))
    } catch (err) {
      finish({ ok: false, stdout, stderr: String(err), code: null })
    }
  })
}

export function timeoutMs(name, fallback, env = process.env) {
  const value = Number(env[name])
  return (Number.isFinite(value) && value > 0 ? value : fallback) * 1000
}

export default {
  id: "brnrd",
  async setup(ctx) {
    const cwd = (ctx.location && ctx.location.directory) || process.cwd()
    const started = new Set()
    const notes = new Map()
    const stopActive = new Map()
    let selfPrompting = false

    await ctx.session.hook("prompt", (event) => {
      if (!selfPrompting && event && event.sessionID) stopActive.set(event.sessionID, false)
    })

    await ctx.session.hook("context", async (event) => {
      const sid = event.sessionID
      if (!sid || started.has(sid)) return
      started.add(sid)
      let boundary = ""
      try {
        const res = await runJack("start", startPayload(sid, cwd), timeoutMs("BRNRD_START_TIMEOUT", START_TIMEOUT_MS / 1000))
        if (res.ok) boundary = res.stdout
      } catch {}
      const core = coreText()
      const message = startMessage(core, boundary)
      if (message) event.system.push({ type: "text", text: message })
      captureSystem(event, core, boundary, process.env.BRNRD_OPENCODE_CAPTURE)
    })

    await ctx.tool.hook("execute.before", async (event) => {
      if (event.sessionID) stopActive.set(event.sessionID, false)
      const claudeName = TOOL_MAP[event.tool]
      if (!claudeName) {
        throw new Error(`brnrd: tool "${event.tool}" has no guard mapping and is refused`)
      }
      const toolInput = toClaudeInput(event.tool, event.input)
      if (!toolInput) throw new Error(`brnrd: tool "${event.tool}" has no guard mapping and is refused`)
      const res = await runJack("pre", prePayload(event.sessionID, cwd, claudeName, event.id, toolInput),
        timeoutMs("BRNRD_PRE_TIMEOUT", PRE_TIMEOUT_MS / 1000))
      if (!res.ok) throw new Error("brnrd could not check this tool call")
      let reply
      try {
        reply = parseReply(res.stdout)
      } catch {
        throw new Error("brnrd could not check this tool call")
      }
      const decision = preDecision(reply)
      if (decision.deny) throw new Error(decision.deny)
      if (decision.updatedInput) {
        const next = fromClaudeInput(event.tool, decision.updatedInput, event.input)
        if (event.input && typeof event.input === "object") {
          for (const key of Object.keys(event.input)) delete event.input[key]
          Object.assign(event.input, next)
        } else {
          event.input = next
        }
      }
      if (decision.note) notes.set(event.id, decision.note)
    })

    await ctx.tool.hook("execute.after", async (event) => {
      const note = notes.get(event.id)
      notes.delete(event.id)
      const claudeName = TOOL_MAP[event.tool]
      if (!claudeName) return
      const toolInput = toClaudeInput(event.tool, event.input)
      let payload
      if (event.status === "completed") {
        payload = postPayload(event.sessionID, cwd, claudeName, event.id, toolInput, toolResponse(event.tool, event.result))
      } else {
        const message = event.error && typeof event.error.message === "string" ? event.error.message : String(event.error || "tool failed")
        payload = failurePayload(event.sessionID, cwd, claudeName, event.id, toolInput, message)
      }
      let context = ""
      try {
        const res = await runJack("post", payload, timeoutMs("BRNRD_POST_TIMEOUT", POST_TIMEOUT_MS / 1000))
        if (res.ok) context = postContext(parseReply(res.stdout))
      } catch {}
      const extra = [note, context].filter((s) => typeof s === "string" && s.length).join("\n\n")
      if (!extra) return
      if (event.status === "completed") {
        const result = event.result && typeof event.result === "object" ? event.result : {}
        const content = result.content
        if (typeof content === "string") {
          event.result = { ...result, content: content ? content + "\n\n" + extra : extra }
        } else if (Array.isArray(content)) {
          event.result = { ...result, content: [...content, { type: "text", text: extra }] }
        } else {
          event.result = { ...result, content: [{ type: "text", text: extra }] }
        }
      } else if (event.error && typeof event.error === "object") {
        try {
          event.error.message = [event.error.message, extra].filter(Boolean).join("\n\n")
        } catch {}
      }
    })

    await ctx.session.hook("experimental.idle", async (event) => {
      const sid = event.sessionID
      if (!sid) return
      const res = await runJack("stop", stopPayload(sid, cwd, Boolean(stopActive.get(sid))),
        timeoutMs("BRNRD_STOP_TIMEOUT", 3600))
      if (!res.ok) return
      let reply
      try {
        reply = parseReply(res.stdout)
      } catch {
        return
      }
      const reason = stopDecision(reply)
      if (!reason) return
      stopActive.set(sid, true)
      selfPrompting = true
      try {
        await ctx.session.prompt({ sessionID: sid, text: reason })
      } finally {
        selfPrompting = false
      }
    })
  },
}
