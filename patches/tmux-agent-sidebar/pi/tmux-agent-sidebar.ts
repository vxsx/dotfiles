// Pi → tmux-agent-sidebar bridge.
//
// Pi has no hook config file, so this extension forwards its lifecycle events
// to the sidebar's `hook.sh pi <event>`, the same entry point Claude Code's
// hooks use. The payloads are parsed by `src/adapter/pi.rs` in the plugin
// (local patch 0012); without that patch the hook exits silently and this
// extension does nothing.
//
// Installed by symlinking this file into ~/.pi/agent/extensions/.
import { spawn } from "node:child_process";
import { homedir } from "node:os";
import { join } from "node:path";

import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

const DEFAULT_HOOK = join(homedir(), ".tmux/plugins/tmux-agent-sidebar/hook.sh");

/** A stuck hook must not hold up the ones queued behind it. */
const HOOK_TIMEOUT_MS = 5000;

/** The reply is shown on one sidebar line; no need to ship a whole essay. */
const MAX_REPLY_CHARS = 2000;

type Payload = Record<string, unknown>;

type AssistantMessage = {
  content?: Array<{ type?: string; text?: string }>;
  stopReason?: string;
  errorMessage?: string;
};

const replyText = (message: AssistantMessage | undefined): string =>
  (message?.content ?? [])
    .filter((part) => part.type === "text" && typeof part.text === "string")
    .map((part) => part.text)
    .join("\n")
    .trim()
    .slice(0, MAX_REPLY_CHARS);

export default function tmuxAgentSidebar(pi: ExtensionAPI) {
  const hookScript = process.env.TMUX_AGENT_SIDEBAR_HOOK || DEFAULT_HOOK;

  // Only an interactive pi that owns a tmux pane has a row to report on. A
  // headless run (`pi -p`, JSON, RPC) started by another agent's shell tool
  // inherits that agent's $TMUX_PANE and would overwrite its row.
  const tracked = (ctx: ExtensionContext) => ctx.mode === "tui" && !!process.env.TMUX_PANE;

  const runHook = (eventName: string, payload: Payload) =>
    new Promise<void>((resolve) => {
      try {
        const child = spawn("bash", [hookScript, "pi", eventName], {
          stdio: ["pipe", "ignore", "ignore"],
        });
        const timer = setTimeout(resolve, HOOK_TIMEOUT_MS);
        const done = () => {
          clearTimeout(timer);
          resolve();
        };
        child.on("error", done);
        child.on("close", done);
        child.stdin.on("error", () => {});
        child.stdin.end(JSON.stringify(payload));
      } catch {
        // Pi keeps working when the sidebar is missing or broken.
        resolve();
      }
    });

  // Hooks run one at a time, in event order, without making pi wait. Each one
  // rewrites the pane's status, so a slow `activity-log` overtaken by the
  // `stop` behind it would leave the row stuck on "running".
  let queue: Promise<void> = Promise.resolve();
  const hook = (ctx: ExtensionContext, eventName: string, payload: Payload = {}) => {
    const body = { cwd: ctx.cwd, session_id: ctx.sessionManager.getSessionId(), ...payload };
    queue = queue.then(() => runHook(eventName, body));
    return queue;
  };

  let running = false;
  let waitingOnDialog = false;
  let lastAssistant: AssistantMessage | undefined;
  const toolArgs = new Map<string, unknown>();

  pi.on("session_start", (event, ctx) => {
    if (!tracked(ctx)) return;
    running = false;
    waitingOnDialog = false;
    lastAssistant = undefined;
    toolArgs.clear();
    hook(ctx, "session-start", { reason: event.reason });
  });

  pi.on("session_shutdown", async (event, ctx) => {
    if (!tracked(ctx)) return;
    // `/new`, `/resume`, `/fork` and `/reload` are followed by a session_start
    // that resets the row; ending it here would make it flicker away.
    if (event.reason !== "quit") return;
    // Pi exits right after this handler, so wait for the hook to be delivered.
    await hook(ctx, "session-end", { reason: event.reason });
  });

  pi.on("before_agent_start", (event, ctx) => {
    if (!tracked(ctx)) return;
    lastAssistant = undefined;
    hook(ctx, "user-prompt-submit", {
      prompt: event.messageType === "user" ? (event.prompt ?? "") : "",
    });
  });

  pi.on("agent_start", (_event, ctx) => {
    if (!tracked(ctx)) return;
    running = true;
  });

  pi.on("message_end", (event, ctx) => {
    if (!tracked(ctx)) return;
    if (event.message.role === "assistant") lastAssistant = event.message as AssistantMessage;
  });

  pi.on("tool_execution_start", (event, ctx) => {
    if (!tracked(ctx)) return;
    toolArgs.set(event.toolCallId, event.args);
  });

  pi.on("tool_execution_end", (event, ctx) => {
    if (!tracked(ctx)) return;
    const args = toolArgs.get(event.toolCallId) ?? {};
    toolArgs.delete(event.toolCallId);
    hook(ctx, "activity-log", {
      tool_name: event.toolName,
      tool_input: args,
      tool_response: { is_error: event.isError },
    });
  });

  // `agent_end` can be followed by a retry, a compaction or a queued message;
  // `agent_settled` is the point where pi really is idle again.
  pi.on("agent_settled", (event, ctx) => {
    if (!tracked(ctx)) return;
    running = false;
    waitingOnDialog = false;
    toolArgs.clear();
    if (event.aborted) {
      hook(ctx, "stop", { aborted: true });
    } else if (lastAssistant?.stopReason === "error") {
      hook(ctx, "stop-failure", { error: lastAssistant.errorMessage ?? "" });
    } else {
      hook(ctx, "stop", { last_message: replyText(lastAssistant) });
    }
    lastAssistant = undefined;
  });

  // A dialog that opens mid-run means the agent is blocked on the user (a
  // permission gate, a question tool). Dialogs the user opens while idle,
  // such as `/model` or `/login`, keep nobody waiting and are ignored.
  pi.on("ui_prompt_start", (event, ctx) => {
    if (!tracked(ctx) || !running) return;
    waitingOnDialog = true;
    hook(ctx, "notification", { kind: event.kind });
  });

  pi.on("ui_prompt_end", (_event, ctx) => {
    if (!tracked(ctx) || !waitingOnDialog) return;
    waitingOnDialog = false;
    // Back to "running" now, rather than when the gated tool finishes.
    if (running) hook(ctx, "user-prompt-submit", { prompt: "" });
  });
}
