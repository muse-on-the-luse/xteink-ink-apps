-- main.lua -- Game Boy xtapp UI glue for XTOS Licorice (API 2.0).
--
-- Screens: a ROM list, then the game with on-screen controls.
-- The emulator core (GB) and the PNG encoder (PNG) arrive via require()
-- from the bundled modules; the device has no require for package files,
-- so bundle.py inlines them into index.lua.
--
-- How ROMs get in: copy .gb files (no spaces in the name) over USB into
-- XTApps/gameboy/files/ on the SD card; they show up in ctx.storage.
-- ROMs over 256 KB must first be split with tools/split_rom.py into
-- 16 KB bank files plus a .rominfo manifest.
--
-- Layout (480x800): game image 0,28 480x432 (3x scale), status line at 466,
-- controls below. ROM list: 9 rows from y=100, footer at y=624, boxed
-- Refresh and Exit buttons at y=664..720 (80 px bottom margin). The X4 Pro
-- has no Back button: exit via the Exit button (ctx:quit()) or the host's
-- Home pad -> Leave app. No audio: the host has no audio API.

local GB = require("gbcore")
local PNG = require("gbpng")

local TICK_MS = 100
local FULL_EVERY = 30        -- full e-ink refresh every N frames (ghosting)
local MAX_SINGLE_ROM = 262144 -- 256 KB; larger ROMs need the split converter

local g = nil
local S = {}                 -- ctx.state (persisted by the host)
local screen = "list"        -- "list" | "play"
local menu_open = false
local roms = {}              -- { name=, title=, size=, kind= }
local list_off = 0
local msg = nil
local err = nil
local gb = nil
local rom_name, rom_base, rom_title, rom_src = nil, nil, nil, "storage"
local img = nil              -- current decoded frame image
local img_mode = "gray8"     -- "gray8" or "gray1" (dithered fallback)
local frames = 0
local fps = 0
local fps_count, fps_t0 = 0, 0
local batt_pct = nil
local batt_t0, autosave_t0 = 0, 0
local touch_zone = nil
local swipe_btn, swipe_release_at = nil, 0
local last_key, key_held = {}, {}

-- ROM list layout (480x800): rows start at y=100, 9 rows of 56 px, then a
-- footer line at y=624 and a real Refresh button at y=664..720, leaving
-- 80 px of bottom margin so nothing sits at the screen edge.
local LIST_ROWS = 9
local LIST_Y0, LIST_RH = 100, 56
-- Bottom row of the list screen: two boxed buttons side by side, both
-- well inside the screen (80 px bottom margin). Exit is here because the
-- X4 Pro has no Back button: the host's Home pad -> Leave app is the
-- system way out, and this button is the in-app equivalent (ctx:quit()).
local REFRESH_BTN = { x = 16, y = 664, w = 216, h = 56 }
local EXIT_BTN = { x = 248, y = 664, w = 216, h = 56 }
local list_total = 0            -- files storage:list() returned at all
local list_seen = {}            -- up to 3 non-matching file names, for diagnosis

local ZONES = {
  { x = 100, y = 528, w = 64, h = 64, btn = "up", label = "^" },
  { x = 36,  y = 592, w = 64, h = 64, btn = "left", label = "<" },
  { x = 164, y = 592, w = 64, h = 64, btn = "right", label = ">" },
  { x = 100, y = 656, w = 64, h = 64, btn = "down", label = "v" },
  { x = 376, y = 560, w = 76, h = 76, btn = "a", label = "A" },
  { x = 284, y = 648, w = 76, h = 76, btn = "b", label = "B" },
  { x = 40,  y = 740, w = 100, h = 44, btn = "select", label = "Select" },
  { x = 160, y = 740, w = 100, h = 44, btn = "start", label = "Start" },
  { x = 300, y = 740, w = 140, h = 44, btn = "menu", label = "Menu" },
}
local MENU = { x = 40, y = 180, w = 400, h = 480 }
local MENU_ROWS = { "Resume", "Save state", "Load state", "Save battery", "Reset game", "Change ROM", "Exit app" }
local MENU_Y0, MENU_RH = 240, 54

------------------------------------------------------------------ small helpers

local function invalidate(full)
  if full then pcall(function() ctx:invalidate("full") end)
  else pcall(function() ctx:invalidate() end) end
end

local function text_w(s)
  local ok, w = pcall(function() return ctx.fonts.medium:measure(s) end)
  if ok and type(w) == "number" and w > 0 then return w end
  return 13 * #s
end

local function ctext(cx, cy, s)
  g:text(cx - text_w(s) // 2, cy - 12, s)
end

local function sanitize(s)
  return (s:gsub("[^%w_%.%-]", "_"))
end

local function millis()
  local ok, ms = pcall(function() return ctx.clock:millis() end)
  if ok and type(ms) == "number" then return ms end
  return 0
end

------------------------------------------------------------------ ROM loading

-- Whole-file read from either user folder: ctx.storage (XTApps/<id>/files/)
-- reads whole files; ctx.files (AppFiles/<id>) reads in 64 KB chunks.
-- Returns the file contents or nil.
local function read_whole(name, src)
  if src == "files" and ctx.files then
    local parts, off = {}, 0
    for _ = 1, 8 do
      local ok, piece = pcall(function() return ctx.files:read(name, off, 65536) end)
      if not ok or type(piece) ~= "string" or piece == "" then break end
      parts[#parts + 1] = piece
      off = off + #piece
      if #piece < 65536 then break end
    end
    local s = table.concat(parts)
    return s ~= "" and s or nil
  end
  local ok, data = pcall(function() return ctx.storage:read(name) end)
  if ok and type(data) == "string" then return data end
  return nil
end

local function file_size(name, src)
  local F = (src == "files" and ctx.files) or ctx.storage
  if not F then return nil end
  local ok, sz = pcall(function() return F:size(name) end)
  if ok and type(sz) == "number" then return sz end
  return nil
end

local function parse_header(data)
  local function byte(off) return string.byte(data, off + 1) or 0 end
  -- Title is 0x134..0x142; byte 0x143 is the CGB flag, which shares the
  -- last title byte, so strip trailing high bytes from the title too.
  local title = data:sub(0x135, 0x144):gsub("%z+$", ""):gsub("%s+$", "")
    :gsub("[\128-\255]+$", "")
  if title == "" then title = "Untitled" end
  local ctype, rsize, ramsize = byte(0x147), byte(0x148), byte(0x149)
  local x = 0
  for i = 0x134, 0x14C do x = (x - byte(i) - 1) & 0xFF end
  return { title = title, type = ctype, rom_size = rsize, ram_size = ramsize,
           cgb = byte(0x143), checksum_ok = (x == byte(0x14D)) }
end

local function load_rom(name, src)
  src = src or "storage"
  local header, loader, base
  if name:lower():sub(-8) == ".rominfo" then
    local raw = read_whole(name, src)
    if not raw then return false, "cannot read " .. name end
    local ok, info = pcall(function() return ctx.json:decode(raw) end)
    if not ok or type(info) ~= "table" then return false, "bad .rominfo: " .. name end
    if info.cgb == 0xC0 then
      return false, "CGB-only game: needs a Game Boy Color"
    end
    base = name:sub(1, -9)
    header = { title = info.title or base, type = info.type,
               rom_size = info.rom_size, ram_size = info.ram_size }
    loader = { bank = function(i)
      local b = read_whole(string.format("%s.b%03d", base, i), src)
      if b then return b end
      return string.rep("\0", 16384)
    end }
  else
    local size = file_size(name, src)
    if not size then return false, "cannot stat " .. name end
    if size > MAX_SINGLE_ROM then
      return false, name .. " is " .. size .. " bytes: split it with tools/split_rom.py"
    end
    local data = read_whole(name, src)
    if not data then return false, "cannot read " .. name end
    header = parse_header(data)
    if not header.checksum_ok then return false, "bad header checksum: " .. name end
    if header.cgb == 0xC0 then
      return false, "CGB-only game: needs a Game Boy Color"
    end
    base = sanitize(name:gsub("%.[Gg][Bb][Cc]?$", ""))
    loader = { bank = function(i)
      local s = i * 16384 + 1
      return data:sub(s, s + 16383)
    end }
  end
  if not GB.is_supported(header.type) then
    return false, "unsupported cartridge type 0x" .. string.format("%02X", header.type)
  end
  local ok, newgb = pcall(GB.new, loader, header)
  if not ok then return false, "GB.new failed: " .. tostring(newgb) end
  gb = newgb
  rom_name, rom_base, rom_title, rom_src = name, base, header.title, src
  local sav = ctx.storage:read(base .. ".sav")
  if sav then pcall(function() gb.load_battery(sav) end) end
  frames = 0
  img_mode = "gray8"
  if img then pcall(function() img:release() end) end
  img = nil
  screen = "play"
  menu_open = false
  err = nil
  S.last_rom = name
  S.last_rom_src = src
  pcall(ctx.save_state)
  return true
end

local function save_battery_now()
  if not gb or not rom_base then return false end
  if not gb.eram_dirty() then return false end
  local data = gb.save_battery()
  if not data then return false end
  local ok = pcall(ctx.storage.write, ctx.storage, rom_base .. ".sav", data)
  if ok then gb.clear_eram_dirty() return true end
  return false
end

-- Leaving the app. The X4 Pro has no Back button, so the app needs its
-- own way out: ctx:quit() is the host exit call (used by the aichat and
-- notebook apps in the licorice-apps repo). The system alternative is the
-- Home pad -> "Leave app", which the host offers and which runs on_leave
-- (battery save) on the way out. If quit() is missing on this build, say
-- so instead of silently doing nothing.
local function exit_app()
  save_battery_now()
  pcall(ctx.save_state)
  local ok = pcall(function() ctx:quit() end)
  if not ok then
    msg = "Exit not available: use Home pad, then Leave app"
    invalidate()
    return false
  end
  return true
end

-- List one user folder (src = "storage" for XTApps/<id>/files/,
-- "files" for AppFiles/<id>). The Dictionary app in the licorice-apps
-- repo checks both, because a user can copy files into either folder
-- over USB; listing storage only misses files copied to the other one.
-- Entries are tables {name, title, size, kind, src}.
local function list_source(src, seen_names)
  local F = (src == "files" and ctx.files) or ctx.storage
  if not F then return 0 end
  local ok, names = pcall(function() return F:list() end)
  if not ok or type(names) ~= "table" then return 0 end
  local total = 0
  for _, v in pairs(names) do
    local n = nil
    if type(v) == "string" then n = v
    elseif type(v) == "table" and type(v.name) == "string" then n = v.name end
    if n then
      total = total + 1
      if not seen_names[n] then
        seen_names[n] = true
        local low = n:lower()
        local kind = nil
        if low:sub(-3) == ".gb" then kind = "single"
        elseif low:sub(-4) == ".gbc" then kind = "gbc"
        elseif low:sub(-8) == ".rominfo" then kind = "split" end
        if kind then
          local size = file_size(n, src) or 0
          local title = n
          if kind == "split" then
            local raw = read_whole(n, src)
            if raw then
              local jok, info = pcall(function() return ctx.json:decode(raw) end)
              if jok and type(info) == "table" and type(info.title) == "string" then
                title = info.title
              end
            end
          end
          roms[#roms + 1] = { name = n, title = title, size = size,
                              kind = kind, src = src }
        else
          -- Remember a few non-matching names so the empty list can show
          -- what is actually in the folder (wrong extension, wrong file...).
          -- Note: files with spaces in the name never reach this list at
          -- all — the storage API does not return them — so they cannot be
          -- shown here; the empty-list text says so explicitly.
          if #list_seen < 3 then list_seen[#list_seen + 1] = n end
        end
      end
    end
  end
  return total
end

local function refresh_list()
  roms = {}
  list_off = 0
  list_total = 0
  list_seen = {}
  local seen_names = {}
  list_total = list_total + list_source("storage", seen_names)
  list_total = list_total + list_source("files", seen_names)
  if list_total == 0 and not ctx.storage and not ctx.files then
    msg = "could not list files"
    return
  end
  table.sort(roms, function(a, b) return a.title:lower() < b.title:lower() end)
end

------------------------------------------------------------------ emulation tick

local function encode_frame()
  local png
  if img_mode == "gray8" then png = PNG.encode(gb.fb)
  else png = PNG.encode1bit(gb.fb) end
  local ok, newimg = pcall(function() return ctx.image:decode(png) end)
  if not ok or not newimg then
    if img_mode == "gray8" then
      img_mode = "gray1" -- fall back to the dithered 1-bit PNG
      png = PNG.encode1bit(gb.fb)
      ok, newimg = pcall(function() return ctx.image:decode(png) end)
    end
  end
  if not ok or not newimg then
    img = nil
    err = "image decode failed"
    return
  end
  if img then pcall(function() img:release() end) end
  img = newimg
  err = nil
end

local function emu_error(m)
  gb = nil
  img = nil
  screen = "list"
  msg = "emulator error: " .. tostring(m)
  refresh_list()
  invalidate(true)
end

function on_tick()
  if screen ~= "play" or not gb or menu_open then return end
  local now = millis()
  if swipe_btn and now >= swipe_release_at then
    gb.set_button(swipe_btn, false)
    swipe_btn = nil
  end
  local t0 = now
  local did = false
  for _ = 1, 3 do
    local ok, ready = pcall(gb.run_frame)
    if not ok then emu_error(tostring(ready)); return end
    if ready then gb.render(); did = true end
    if millis() - t0 > 50 then break end
  end
  if did then
    frames = frames + 1
    fps_count = fps_count + 1
    encode_frame()
    invalidate(frames % FULL_EVERY == 0)
  end
  now = millis()
  if now - fps_t0 >= 1000 then
    fps = fps_count * 1000 // math.max(1, now - fps_t0)
    fps_count = 0
    fps_t0 = now
  end
  if now - batt_t0 > 30000 then
    batt_t0 = now
    local ok, b = pcall(function() return ctx.device:battery() end)
    if ok and type(b) == "table" and type(b.percent) == "number" then batt_pct = b.percent end
  end
  if now - autosave_t0 > 60000 then
    autosave_t0 = now
    save_battery_now()
  end
end

------------------------------------------------------------------ drawing

local function draw_zones()
  for _, z in ipairs(ZONES) do
    local pressed = false
    if touch_zone == z then pressed = true end
    if key_held then
      for _, b in pairs(key_held) do if b == z.btn then pressed = true end end
    end
    g:rect(z.x, z.y, z.w, z.h)
    if pressed then
      g:rect(z.x + 2, z.y + 2, z.w - 4, z.h - 4)
      g:rect(z.x + 4, z.y + 4, z.w - 8, z.h - 8)
    end
    ctext(z.x + z.w // 2, z.y + z.h // 2, z.label)
  end
end

local function draw_play()
  if img then g:image(img, 0, 28, { w = 480, h = 432 }) end
  local status = (rom_title or "Game Boy") .. "  " .. fps .. " fps"
  if batt_pct then status = status .. "  batt " .. batt_pct .. "%" end
  if img_mode == "gray1" then status = status .. "  [1-bit]" end
  if err then status = status .. "  " .. err end
  g:text(8, 466, status)
  g:line(8, 508, 472, 508)
  draw_zones()
  if msg then ctext(240, 700, msg) end
end

local function draw_list()
  g:text(16, 24, "Game Boy")
  g:text(16, 56, "ROMs in XTApps/gameboy/files/")
  if #roms == 0 then
    -- Diagnostic empty state: say exactly where ROMs belong, what counts,
    -- and how many files the folders actually hold, so a wrong-folder or
    -- wrong-extension copy is visible instead of a bare "No ROMs found."
    -- Both user folders are checked (storage + files); see refresh_list.
    g:text(16, 120, "No ROMs found.")
    g:text(16, 152, "Files in these folders: " .. list_total ..
      " (" .. #roms .. " usable ROMs)")
    g:text(16, 184, "Folder: XTApps/gameboy/files/")
    g:text(16, 216, "Also checked: AppFiles/gameboy/")
    g:text(16, 248, "Accepted: .gb, .gbc, .rominfo")
    g:text(16, 280, "(not .zip; CGB-only games won't run)")
    g:text(16, 312, "No spaces in file names — files")
    g:text(16, 344, "with spaces do not show up here.")
    g:text(16, 376, "Single .gb max 256 KB; larger ones")
    g:text(16, 408, "need tools/split_rom.py first.")
    if #list_seen > 0 then
      local seen = "Seen here: "
      for i, nm in ipairs(list_seen) do
        if i > 1 then seen = seen .. ", " end
        local n = nm
        if #n > 20 then n = n:sub(1, 20) .. "..." end
        seen = seen .. n
      end
      if #seen > 34 then seen = seen:sub(1, 34) .. "..." end
      g:text(16, 440, seen)
    end
    g:text(16, 472, "Supply your own legally dumped ROMs.")
  else
    local shown = 0
    for i = list_off + 1, math.min(#roms, list_off + LIST_ROWS) do
      local r = roms[i]
      local y = LIST_Y0 + shown * LIST_RH
      g:rect(16, y, 448, 48)
      local label = r.title
      if #label > 30 then label = label:sub(1, 30) .. "..." end
      g:text(28, y + 12, label)
      local info = r.kind .. "  " .. r.size .. " B"
      g:text(472 - text_w(info) - 12, y + 12, info)
      shown = shown + 1
    end
  end
  -- Footer line (y=624) and the two buttons (y=664..720) all sit well
  -- inside the screen: 80 px of margin below the buttons.
  if msg then
    g:text(16, 624, msg)
  elseif #roms > LIST_ROWS then
    g:text(16, 624, "swipe up/down to scroll (" .. (list_off + 1) .. "-" ..
      math.min(#roms, list_off + LIST_ROWS) .. " of " .. #roms .. ")")
  else
    g:text(16, 624, "Tap a ROM to play. (" .. #roms .. " ROMs)")
  end
  local function button(b, label)
    g:rect(b.x, b.y, b.w, b.h)
    g:rect(b.x + 2, b.y + 2, b.w - 4, b.h - 4)
    ctext(b.x + b.w // 2, b.y + b.h // 2, label)
  end
  button(REFRESH_BTN, "Refresh list")
  button(EXIT_BTN, "Exit")
end

local function draw_menu()
  -- Menu replaces the game view (white background); the game is paused.
  g:rect(MENU.x, MENU.y, MENU.w, MENU.h)
  g:rect(MENU.x + 2, MENU.y + 2, MENU.w - 4, MENU.h - 4)
  ctext(240, MENU.y + 18, rom_title or "Game Boy")
  ctext(240, MENU.y + 46, "frame " .. frames .. "  " .. fps .. " fps")
  for i, label in ipairs(MENU_ROWS) do
    local y = MENU_Y0 + (i - 1) * MENU_RH
    g:rect(MENU.x + 16, y, MENU.w - 32, 48)
    ctext(240, y + 12, label)
  end
  if msg then ctext(240, MENU.y + MENU.h - 36, msg) end
end

function on_draw(_, canvas)
  if canvas then g = canvas end
  g:clear(0)
  if screen == "list" then draw_list()
  elseif screen == "play" then
    if menu_open then draw_menu() else draw_play() end
  end
end

------------------------------------------------------------------ input

local function zone_at(x, y)
  for _, z in ipairs(ZONES) do
    if x >= z.x and x < z.x + z.w and y >= z.y and y < z.y + z.h then return z end
  end
  return nil
end

local function press_button(btn, down)
  if btn == "menu" then
    if down then
      menu_open = not menu_open
      invalidate()
    end
    return
  end
  if gb then gb.set_button(btn, down) end
end

local function in_button(b, x, y)
  return x >= b.x and x < b.x + b.w and y >= b.y and y < b.y + b.h
end

local function handle_list_tap(x, y)
  -- Refresh and Exit are real boxed buttons at y=664..720 (80 px margin
  -- below them), not bare text at the screen edge.
  if in_button(REFRESH_BTN, x, y) then
    refresh_list()
    msg = nil
    invalidate()
    return
  end
  if in_button(EXIT_BTN, x, y) then
    exit_app()
    return
  end
  if y < LIST_Y0 then return end
  local idx = list_off + ((y - LIST_Y0) // LIST_RH) + 1
  if idx < 1 or idx > #roms then return end
  local ok, errm = load_rom(roms[idx].name, roms[idx].src)
  if not ok then
    msg = errm
    invalidate()
  end
end

local function handle_menu_tap(x, y)
  if y < MENU_Y0 then return end
  local idx = ((y - MENU_Y0) // MENU_RH) + 1
  if idx < 1 or idx > #MENU_ROWS then return end
  if idx == 1 then
    menu_open = false
  elseif idx == 2 then
    if gb then
      local data = gb.save_state()
      local ok = pcall(ctx.storage.write, ctx.storage, rom_base .. ".state", data)
      msg = ok and "State saved" or "State save failed"
    end
    menu_open = false
  elseif idx == 3 then
    if gb then
      local data = ctx.storage:read(rom_base .. ".state")
      if data then
        local ok, em = gb.load_state(data)
        msg = ok and "State loaded" or ("Load failed: " .. tostring(em))
      else
        msg = "No save state yet"
      end
    end
    menu_open = false
  elseif idx == 4 then
    msg = save_battery_now() and "Battery saved" or "Nothing to save"
    menu_open = false
  elseif idx == 5 then
    local ok, errm = load_rom(rom_name, rom_src)
    if not ok then msg = errm end
    menu_open = false
  elseif idx == 6 then
    if img then pcall(function() img:release() end) end
    img = nil
    gb = nil
    menu_open = false
    screen = "list"
    refresh_list()
  elseif idx == 7 then
    menu_open = false
    exit_app()
    return
  end
  invalidate()
end

local function handle_key(ev)
  local st = ev.phase or ev.state
  local key = ev.key
  -- NOTE: the X4 Pro has no Back button, so this branch never fires on
  -- this device; the menu is opened with the on-screen Menu button and
  -- the app is left with the Exit button or the Home pad -> Leave app.
  -- Kept for devices that do have a back key.
  if key == "back" then
    if st ~= nil and st ~= "up" then return true end
    if screen == "play" then
      menu_open = not menu_open
      invalidate()
      return true
    end
    return false -- let the host offer to leave from the list
  end
  if screen ~= "play" or menu_open then return true end
  local now = millis()
  if st == "down" then
    -- Side buttons send more than one event per press: dedupe within 250 ms.
    if last_key[key] and now - last_key[key] < 250 then return true end
    last_key[key] = now
    local btn = key
    if key == "ok" then btn = "a" end
    if btn == "up" or btn == "down" or btn == "left" or btn == "right" or btn == "a" then
      if gb then gb.set_button(btn, true) end
      key_held[key] = btn
      invalidate()
    end
  elseif st == "up" then
    local btn = key_held[key]
    if btn and gb then gb.set_button(btn, false) end
    key_held[key] = nil
    invalidate()
  end
  return true
end

function on_input(_, ev)
  if type(ev) ~= "table" then return false end
  if ev.type == "key" then return handle_key(ev) end
  if ev.type ~= "pointer" then return false end
  local phase = ev.phase
  if screen == "list" then
    if phase == "up" then
      local gs = ev.gesture
      -- BUG FIX: the host reports a plain tap-up with gesture == nil as
      -- often as with gesture == "tap" (the Dictionary and Ink Home apps
      -- both accept nil-or-tap). Requiring "tap" made every list tap —
      -- Refresh and ROM rows alike — dead on the device.
      if gs == nil or gs == "tap" then handle_list_tap(ev.x or 0, ev.y or 0)
      elseif gs == "swipe_up" then
        list_off = math.min(math.max(0, #roms - LIST_ROWS), list_off + 5)
        invalidate()
      elseif gs == "swipe_down" then
        list_off = math.max(0, list_off - 5)
        invalidate()
      end
    end
    return true
  end
  -- play screen
  if menu_open then
    if phase == "up" and (ev.gesture == nil or ev.gesture == "tap") then
      handle_menu_tap(ev.x or 0, ev.y or 0)
    end
    return true
  end
  if phase == "down" then
    local z = zone_at(ev.x, ev.y)
    if z then
      touch_zone = z
      press_button(z.btn, true)
      invalidate()
    end
    return true
  elseif phase == "move" then
    local z = zone_at(ev.x, ev.y)
    if z ~= touch_zone then
      if touch_zone then press_button(touch_zone.btn, false) end
      touch_zone = z
      if z then press_button(z.btn, true) end
      invalidate()
    end
    return true
  elseif phase == "up" then
    if touch_zone then press_button(touch_zone.btn, false); touch_zone = nil end
    local gs = ev.gesture
    if gs == "swipe_left" or gs == "swipe_right" or gs == "swipe_up" or gs == "swipe_down" then
      local dir = gs:sub(7) -- "left" / "right" / "up" / "down"
      if gb then gb.set_button(dir, true) end
      swipe_btn = dir
      swipe_release_at = millis() + 150
    end
    invalidate()
    return true
  end
  return true
end

------------------------------------------------------------------ lifecycle

function on_load(c)
  c = c or ctx
  if type(c.state) ~= "table" then c.state = {} end
  S = c.state
  pcall(function() ctx:set_tick(TICK_MS) end)
  refresh_list()
  local now = millis()
  fps_t0 = now
  batt_t0 = now
  autosave_t0 = now
  if type(S.last_rom) == "string" and S.last_rom ~= "" then
    local ok, errm = load_rom(S.last_rom, S.last_rom_src)
    if not ok then msg = errm end
  end
end

-- BUG FIX: the host can suspend the app instead of unloading it when the
-- user leaves, so reopening it does not always rerun on_load and the ROM
-- list stayed stale after copying files over USB. on_resume (used by the
-- bookworm/offlinemap/xkcd apps in the licorice-apps repo) rescans the
-- folders whenever the app comes back to the foreground.
function on_resume()
  if screen == "list" then refresh_list() end
  invalidate()
end

function on_leave()
  save_battery_now()
  pcall(ctx.save_state)
end

-- Test hook (PC smoke test only): never set on the device.
if rawget(_G, "__TEST") then
  __TEST.api = {
    screen = function() return screen end,
    roms = function() return roms end,
    gb = function() return gb end,
    msg = function() return msg end,
    img = function() return img end,
    img_mode = function() return img_mode end,
    load_rom = load_rom,
    refresh_list = refresh_list,
    storage_total = function() return list_total end,
    seen_names = function() return list_seen end,
  }
end
