-- Describes every split in every session, for the ctrl+a w list in init.lua.
-- Run with `rex do`, on its own connection: Rex only describes sessions the
-- connection is attached to, and an action would attach the app's own.
local terminal = "com.superlogical.terminal"
local rows = {}
for _, session in ipairs(rex.call("session.list").sessions) do
  local attached = rex.call("session.attach", { session_id = session.session_id })
  for tab, window in ipairs(attached and attached.view.windows or {}) do
    for _, layer in ipairs(window.layers or {}) do
      for _, block in ipairs(layer.blocks or {}) do
        local at = { session_id = session.session_id, block_id = block.block_id }
        local process = rex.block.call(terminal, "process", at) or {}
        local program = process.foreground or {}
        local cwd, home = program.cwd or "", process.home
        if home and cwd:sub(1, #home) == home then cwd = "~" .. cwd:sub(#home + 1) end
        rows[#rows + 1] = {
          session_id = session.session_id,
          window_id = window.window_id,
          block_id = block.block_id,
          session = session.label,
          tab = tab,
          tab_name = not window.label:find("^Window %x+$") and window.label or nil,
          label = block.label,
          title = (rex.block.call(terminal, "title", at) or {}).title,
          program = program.name,
          cwd = cwd,
        }
      end
    end
  end
end
return rows
