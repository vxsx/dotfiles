-- tmux (prefix ctrl+a)
rex.bind("ctrl+a>a", "pane.send_key", { key = "ctrl+a" })
rex.bind("ctrl+a>shift+\\", "pane.split", { direction = "right" })
rex.bind("ctrl+a>shift+-", "pane.split", { direction = "down" })
rex.bind("ctrl+a>r", "client.config.reload")
rex.bind("ctrl+a>s", "session.switch")
rex.bind("ctrl+a>c", "client.tab.new")
rex.bind("ctrl+a>e", "client.sidebar.activity.toggle")
rex.bind("ctrl+a>n", "client.tab.next")
rex.bind("ctrl+a>p", "client.tab.previous")
rex.bind("ctrl+a>,", "client.tab.rename")
rex.bind("ctrl+a>shift+4", "session.rename") -- $

-- iTerm2: ctrl+number keys that send a control character
rex.bind("ctrl+-", "pane.send_key", { key = "ctrl+shift+-" }) -- 0x1f
rex.bind("ctrl+2", "pane.send_key", { key = "ctrl+space" }) -- 0x00
rex.bind("ctrl+3", "pane.send_key", { key = "esc" }) -- 0x1b
rex.bind("ctrl+4", "pane.send_key", { key = "ctrl+\\" }) -- 0x1c
rex.bind("ctrl+5", "pane.send_key", { key = "ctrl+]" }) -- 0x1d
rex.bind("ctrl+6", "pane.send_key", { key = "ctrl+shift+6" }) -- 0x1e
rex.bind("ctrl+7", "pane.send_key", { key = "ctrl+shift+-" }) -- 0x1f
rex.bind("ctrl+8", "pane.send_key", { key = "backspace" }) -- 0x7f

-- ctrl+h/j/k/l focus the split in that direction. While vim or fzf runs in the
-- pane they get the key instead, matching the same names as vim-tmux-navigator.
local function wants_nav_keys(program)
  local name = program:gsub("%s+$", ""):gsub("^.*/", ""):lower():gsub("^g", ""):gsub("diff$", "")
  return name == "view" or name == "fzf" or name:find("^l?n?vim?x?$") ~= nil
end

local function pane_wants_nav_keys(ctx)
  local p = rex.block.call("com.superlogical.terminal", "process", { block_id = ctx.block_id })
  if not p then return false end
  if p.foreground and wants_nav_keys(p.foreground.name or "") then return true end

  -- Rex doesn't report fzf when a shell widget or pipe starts it, so look at
  -- everything on the pane's tty. rex.exec runs on this Mac: local panes only.
  if ctx.server or not p.child then return false end
  local r = rex.exec({
    "/bin/sh", "-c", 'ps -o state= -o comm= -t "$(ps -o tty= -p "$1")"', "sh", tostring(p.child.pid),
  }, { timeout = 1 })
  if not (r and r.ok) then return false end
  for state, program in r.stdout:gmatch("(%S+)%s+([^\n]+)") do
    if not state:find("^[TXZ]") and wants_nav_keys(program) then return true end
  end
  return false
end

rex.action{
  name = "focus_split",
  title = "Focus Split (or Pass Key to Vim)",
  args = { direction = "string", key = "string" },
  repeats = true,
  run = function(ctx, args)
    if pane_wants_nav_keys(ctx) then
      rex.client.queue("pane.send_key", { key = args.key })
    else
      -- wrap jumps sideways when nothing lies in that direction, so stop at the edge
      rex.client.queue("pane.focus", { direction = args.direction, wrap = false })
    end
  end,
}

rex.bind("ctrl+h", "focus_split", { direction = "left", key = "ctrl+h" })
rex.bind("ctrl+j", "focus_split", { direction = "down", key = "ctrl+j" })
rex.bind("ctrl+k", "focus_split", { direction = "up", key = "ctrl+k" })
rex.bind("ctrl+l", "focus_split", { direction = "right", key = "ctrl+l" })

-- cmd+number and ctrl+a number count tabs within the current session. Rex's own
-- client.tab.goto counts through the tabs of every session.
rex.action{
  name = "session_tab",
  title = "Go to Tab in This Session",
  args = { index = "integer" },
  run = function(ctx, args)
    local view, err = rex.call("session.view", { session_id = ctx.session_id })
    if not view then error(err, 0) end
    local tab = view.windows[args.index == -1 and #view.windows or args.index]
    if tab then
      rex.client.queue("session.select", { session_id = ctx.session_id, window_id = tab.window_id })
    end
  end,
}

for i = 1, 9 do
  rex.bind("ctrl+a>" .. i, "session_tab", { index = i })
  -- cmd+9 is the last tab, as in Rex
  rex.bind("cmd+[Digit" .. i .. "]", "session_tab", { index = i == 9 and -1 or i })
end

-- ctrl+a w lists every session, tab and split. It stands in for Rex's own list
-- (pane.go_to, cmd+p), which doesn't open in Rex 1.0.1.
local home = os.getenv("HOME")
local rex_cli = home .. "/Library/Application Support/com.superlogical.rex/RexServer/Versions/Current/Rex Server.app/Contents/MacOS/rex"

local function run_rex(...)
  local r, err = rex.exec({ rex_cli, ... }, { timeout = 5 })
  if not r then error(err, 0) end
  if not r.ok then error(r.stderr, 0) end
  return r.stdout
end

rex.action{
  name = "go_to_split",
  title = "Go to Session, Tab or Split…",
  run = function(ctx)
    local items = {}
    for _, s in ipairs(rex.json.decode(run_rex("do", home .. "/.config/rex/list_splits.lua", "--json"))) do
      local name = s.title and s.title ~= "" and s.title or s.program or s.label
      local tab = s.tab_name and s.tab .. " " .. s.tab_name or s.tab
      items[#items + 1] = {
        id = table.concat({ s.session_id, s.window_id, s.block_id }, "|"),
        title = ("%s:%s  %s"):format(s.session, tab, name),
        subtitle = s.cwd,
        detail = s.block_id == ctx.block_id and "current" or s.program,
        icon = "terminal",
      }
    end
    local choice = rex.ui.pick{ title = "Go to", placeholder = "Session, tab or split", items = items }
    if not choice then return end
    local session_id, window_id, block_id = choice:match("^(.-)|(.-)|(.+)$")
    run_rex("focus", block_id, "-s", session_id)
    -- the app doesn't change tab for that by itself
    rex.client.queue("session.select", { session_id = session_id, window_id = window_id })
  end,
}

rex.bind("ctrl+a>w", "go_to_split")
