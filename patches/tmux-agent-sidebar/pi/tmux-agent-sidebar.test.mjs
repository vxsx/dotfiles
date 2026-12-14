// Run with: node --test ~/.dotfiles/patches/tmux-agent-sidebar/pi/
//
// The extension is driven through a fake Pi API, and `hook.sh` is replaced by
// a recorder script, so nothing here touches tmux or the sidebar binary.
import assert from "node:assert/strict";
import { chmodSync, existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, test } from "node:test";

import tmuxAgentSidebar from "./tmux-agent-sidebar.ts";

let dir;
let recordFile;

// Appends "<agent>\t<event>\t<stdin json>" per call. A payload carrying
// `"slow":true` is held back first, to prove later hooks cannot overtake it.
const RECORDER = `#!/usr/bin/env bash
payload=$(cat)
case "$payload" in *'"slow":true'*) sleep 0.3 ;; esac
printf '%s\\t%s\\t%s\\n' "$1" "$2" "$payload" >> "$RECORD_FILE"
`;

beforeEach(() => {
  dir = mkdtempSync(join(tmpdir(), "pi-sidebar-test-"));
  recordFile = join(dir, "calls.tsv");
  const recorder = join(dir, "hook.sh");
  writeFileSync(recorder, RECORDER);
  chmodSync(recorder, 0o755);
  process.env.TMUX_AGENT_SIDEBAR_HOOK = recorder;
  process.env.RECORD_FILE = recordFile;
  process.env.TMUX_PANE = "%42";
});

afterEach(() => {
  rmSync(dir, { recursive: true, force: true });
});

const load = () => {
  const handlers = {};
  tmuxAgentSidebar({ on: (name, handler) => (handlers[name] = handler) });
  const emit = (name, event = {}, ctx = tui) => handlers[name]?.(event, ctx);
  return emit;
};

const tui = { mode: "tui", cwd: "/repo", sessionManager: { getSessionId: () => "ses-1" } };

const recorded = () =>
  existsSync(recordFile)
    ? readFileSync(recordFile, "utf8")
        .split("\n")
        .filter(Boolean)
        .map((line) => {
          const [agent, event, payload] = line.split("\t");
          return { agent, event, payload: JSON.parse(payload) };
        })
    : [];

/** Wait until `count` hook calls were recorded, then return them all. */
const calls = async (count) => {
  const deadline = Date.now() + 5000;
  while (recorded().length < count && Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  return recorded();
};

const assistant = (text, extra = {}) => ({
  message: {
    role: "assistant",
    content: [
      { type: "thinking", thinking: "private reasoning" },
      { type: "text", text },
    ],
    stopReason: "stop",
    ...extra,
  },
});

test("reports a session start with its cwd, session id and reason", async () => {
  const emit = load();
  emit("session_start", { reason: "resume" });

  assert.deepEqual(await calls(1), [
    {
      agent: "pi",
      event: "session-start",
      payload: { cwd: "/repo", session_id: "ses-1", reason: "resume" },
    },
  ]);
});

test("reports the user's prompt when a run starts", async () => {
  const emit = load();
  emit("before_agent_start", { messageType: "user", prompt: "fix the bug" });

  assert.deepEqual(await calls(1), [
    {
      agent: "pi",
      event: "user-prompt-submit",
      payload: { cwd: "/repo", session_id: "ses-1", prompt: "fix the bug" },
    },
  ]);
});

test("reports a run started by an extension message as running, with no prompt text", async () => {
  const emit = load();
  emit("before_agent_start", { messageType: "custom", message: { content: "internal" } });

  const [call] = await calls(1);
  assert.equal(call.event, "user-prompt-submit");
  assert.equal(call.payload.prompt, "");
});

test("logs a finished tool call with the arguments it was started with", async () => {
  const emit = load();
  emit("tool_execution_start", { toolCallId: "t1", toolName: "read", args: { path: "/repo/a.rs" } });
  emit("tool_execution_end", { toolCallId: "t1", toolName: "read", result: {}, isError: false });

  assert.deepEqual(await calls(1), [
    {
      agent: "pi",
      event: "activity-log",
      payload: {
        cwd: "/repo",
        session_id: "ses-1",
        tool_name: "read",
        tool_input: { path: "/repo/a.rs" },
        tool_response: { is_error: false },
      },
    },
  ]);
});

test("reports the final reply text when the run settles", async () => {
  const emit = load();
  emit("message_end", assistant("First answer."));
  emit("message_end", { message: { role: "toolResult", content: [{ type: "text", text: "tool output" }] } });
  emit("message_end", assistant("  All done.  "));
  emit("agent_settled", { aborted: false });

  assert.deepEqual(await calls(1), [
    {
      agent: "pi",
      event: "stop",
      payload: { cwd: "/repo", session_id: "ses-1", last_message: "All done." },
    },
  ]);
});

test("does not carry a reply over from the previous run", async () => {
  const emit = load();
  emit("message_end", assistant("Old answer."));
  emit("agent_settled", { aborted: false });
  emit("before_agent_start", { messageType: "user", prompt: "next" });
  emit("agent_settled", { aborted: false });

  const stops = (await calls(3)).filter((call) => call.event === "stop");
  assert.deepEqual(
    stops.map((call) => call.payload.last_message),
    ["Old answer.", ""],
  );
});

test("reports an aborted run as aborted, not as a completed one", async () => {
  const emit = load();
  emit("message_end", assistant("partial"));
  emit("agent_settled", { aborted: true });

  assert.deepEqual(await calls(1), [
    {
      agent: "pi",
      event: "stop",
      payload: { cwd: "/repo", session_id: "ses-1", aborted: true },
    },
  ]);
});

test("reports a run that ended on a provider error as a failure", async () => {
  const emit = load();
  emit("message_end", {
    message: { role: "assistant", content: [], stopReason: "error", errorMessage: "503 upstream" },
  });
  emit("agent_settled", { aborted: false });

  assert.deepEqual(await calls(1), [
    {
      agent: "pi",
      event: "stop-failure",
      payload: { cwd: "/repo", session_id: "ses-1", error: "503 upstream" },
    },
  ]);
});

test("flags a dialog that interrupts a run, and reports running again when it closes", async () => {
  const emit = load();
  emit("agent_start");
  emit("ui_prompt_start", { reason: "ui_prompt", kind: "confirm", title: "Allow rm -rf?" });
  emit("ui_prompt_end", {});

  assert.deepEqual(await calls(2), [
    {
      agent: "pi",
      event: "notification",
      payload: { cwd: "/repo", session_id: "ses-1", kind: "confirm" },
    },
    {
      agent: "pi",
      event: "user-prompt-submit",
      payload: { cwd: "/repo", session_id: "ses-1", prompt: "" },
    },
  ]);
});

test("ignores dialogs the user opens while pi is idle", async () => {
  // `/model`, `/login` and friends open dialogs too. Nobody is being kept
  // waiting then, so they must not mark the pane as blocked.
  const emit = load();
  emit("ui_prompt_start", { reason: "ui_prompt", kind: "select" });
  emit("ui_prompt_end", {});
  emit("agent_start");
  emit("agent_settled", { aborted: false });
  emit("ui_prompt_start", { reason: "ui_prompt", kind: "select" });
  emit("ui_prompt_end", {});
  emit("session_start", { reason: "startup" });

  assert.deepEqual(
    (await calls(2)).map((call) => call.event),
    ["stop", "session-start"],
  );
});

test("reports the session end on quit, and has delivered it before the handler returns", async () => {
  const emit = load();
  await emit("session_shutdown", { reason: "quit" });

  assert.deepEqual(recorded(), [
    {
      agent: "pi",
      event: "session-end",
      payload: { cwd: "/repo", session_id: "ses-1", reason: "quit" },
    },
  ]);
});

test("stays silent when a session is replaced rather than quit", async () => {
  // `/new`, `/resume`, `/fork` and `/reload` are followed by a session_start
  // that resets the row; ending it first would make the row flicker away.
  const emit = load();
  for (const reason of ["new", "resume", "fork", "reload"]) {
    await emit("session_shutdown", { reason });
  }
  emit("session_start", { reason: "new" });

  assert.deepEqual(
    (await calls(1)).map((call) => call.event),
    ["session-start"],
  );
});

test("stays silent outside the terminal UI", async () => {
  // A `pi -p` run started by another agent's shell tool inherits that agent's
  // $TMUX_PANE and would overwrite its row.
  const emit = load();
  const print = { ...tui, mode: "print" };
  emit("session_start", { reason: "startup" }, print);
  emit("before_agent_start", { messageType: "user", prompt: "hi" }, print);
  emit("agent_settled", { aborted: false }, print);
  await emit("session_shutdown", { reason: "quit" }, print);
  emit("session_start", { reason: "startup" });

  assert.equal((await calls(1)).length, 1);
});

test("stays silent outside tmux", async () => {
  delete process.env.TMUX_PANE;
  const emit = load();
  emit("session_start", { reason: "startup" });
  emit("before_agent_start", { messageType: "user", prompt: "hi" });
  await emit("session_shutdown", { reason: "quit" });

  assert.deepEqual(recorded(), []);
});

test("delivers hooks in the order the events happened", async () => {
  // A slow hook must not be overtaken: a late activity-log landing after the
  // stop would flip the row back to "running" for good.
  const emit = load();
  emit("tool_execution_start", { toolCallId: "t1", toolName: "bash", args: { command: "ls", slow: true } });
  emit("tool_execution_end", { toolCallId: "t1", toolName: "bash", result: {}, isError: false });
  emit("agent_settled", { aborted: false });

  assert.deepEqual(
    (await calls(2)).map((call) => call.event),
    ["activity-log", "stop"],
  );
});
