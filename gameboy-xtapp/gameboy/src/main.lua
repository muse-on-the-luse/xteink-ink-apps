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
--
-- Timing is tick-based, not wall-clock-based: on_tick runs at 100 ms and
-- the emulator advances in small cycle slices per tick (see
-- run_budgeted), because a whole Lua frame can block the device thread
-- for hundreds of ms. All timers (fps, battery, autosave, key dedupe)
-- count ticks, never ctx.clock:millis(). Button presses are the one
-- exception: their minimum duration is measured in emulated cycles
-- (see MIN_PRESS_CYCLES), because what matters is that the game, which
-- polls the joypad about once per emulated frame, actually sees them.
--
-- Frame skipping (on by default, menu: Frame skip): render + PNG encode
-- is most of the per-frame cost, so only every (skip+1)th emulated frame
-- is rendered and displayed; the core still runs every frame, so game
-- state, timing and input polling are unaffected -- render() reads the
-- current VRAM/OAM/registers, so a displayed frame is exact, and the
-- dirty flag simply stays set across skipped frames. "Auto" (default)
-- adjusts the skip once a second, but with a displayed-rate floor: the
-- first Auto chased real-time emulated fps (45-58 band) and maxed the
-- skip on slow games, collapsing the displayed rate to ~1 fps (Super
-- Mario Land read 7/1 fps at skip 3) -- the game ran faster but the
-- picture updated so rarely it felt even slower. Auto now caps the
-- skip by emulated-rate band (skip <= 1 below 20 emulated fps, <= 2
-- below 35) and only raises it when the projected displayed rate
-- stays at least ~5 fps. Fixed Off/1/2/3 remain in the menu.

local GB = require("gbcore")
local PNG = require("gbpng")

local TICK_MS = 100
local FULL_EVERY = 30        -- full e-ink refresh every N *displayed* frames
-- (ghosting). Counting emulated frames was a frame-skip regression:
-- at skip 3 a full refresh fired every ~8 displayed frames, and a
-- full refresh is the most expensive thing the host does.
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
local img_mode = "gray1"     -- "gray1" or "gray8" (1-bit is the default:
-- it encodes ~1.8x faster than 8-bit, the PNG is ~8x smaller so the
-- host decodes it faster, and in a normal (non-gray) frame the host
-- dithers an 8-bit PNG to 1-bit anyway. The menu offers 8-bit for
-- the finer dither if the coarser 1-bit look bothers you.)
local frames = 0
local fps = 0
local fps_count = 0
-- Frame skipping: skip_mode is "auto" (default) or a fixed 0..3,
-- persisted in ctx.state (S.skip_mode). auto_skip is Auto's current
-- value; since_display counts emulated frames skipped since the last
-- displayed one. disp_frames/fps_disp are the displayed-frame totals
-- behind the "emu/displayed fps" status readout.
local SKIP_MAX = 3
local skip_mode = "auto"
local auto_skip = 1
local since_display = 0
local disp_frames = 0
local since_full = 0         -- displayed frames since last full refresh
local fps_disp = 0
local fps_disp_count = 0
local batt_pct = nil
local touch_zone = nil
-- Tick-based bookkeeping (NOT wall-clock): ctx.clock:millis() is not
-- guaranteed to advance on the device, and every timer that depended on
-- it silently broke when it didn't — the side-key 250 ms dedupe made each
-- key work exactly once, swipe presses never released, fps stayed 0, and
-- the battery/autosave timers never fired. Ticks are 100 ms by set_tick.
local tick_count = 0
local key_held = {}
-- Minimum press duration, in emulated cycles: two whole frames. A tap
-- used to release after ~2 ticks, but a tick only advances ~20,000
-- cycles when the host clock is frozen (and a variable slice otherwise),
-- so a tap could be over in well under one 70,224-cycle frame -- before
-- the game's once-per-frame joypad poll ever ran, making the press
-- invisible. Every press (tap-up, quick down+up, swipe, side key) now
-- stays down until at least this much emulated time has passed; a real
-- hold longer than that still releases the moment the finger lifts.
local MIN_PRESS_CYCLES = 2 * 70224
local press_since = {}      -- btn -> gb.cycles() when the press started
local pending_release = {}  -- btn -> cycle at which it may release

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
-- Menu box sized for 9 rows (Frame skip joined Display at the bottom):
-- rows at MENU_Y0=180, 54 px apart, last row ends at 660, message line
-- below it, box bottom at 740.
local MENU = { x = 40, y = 120, w = 400, h = 620 }
local MENU_ROWS = { "Resume", "Save state", "Load state", "Save battery", "Reset game", "Change ROM", "Exit app", "Display", "Frame skip" }
local MENU_Y0, MENU_RH = 180, 54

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
  disp_frames = 0
  since_full = 0
  since_display = 0
  -- No button state may leak into the new game: press timestamps are in
  -- the old core's cycle count, which the new core restarts from zero.
  press_since = {}
  pending_release = {}
  touch_zone = nil
  key_held = {}
  -- img_mode is NOT reset here: the display choice survives a ROM
  -- change (and a Reset from the menu).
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

-- Run the emulator in small cycle slices instead of whole frames. A
-- 70224-cycle frame in pure Lua can take hundreds of ms on the ESP32-S3,
-- and the old loop ran up to 3 whole frames per tick, checking the 50 ms
-- budget only *between* frames — so one tick could block the Lua thread
-- for seconds, during which no input was processed and nothing redrew.
-- The game then looked frozen on its loading/title screen while actually
-- just advancing imperceptibly. Slices of 4000 cycles keep every tick
-- short; a frame is rendered (and the screen invalidated) as soon as a
-- slice completes a VBlank. The time budget uses millis() when it
-- advances; if the host clock is frozen, a fixed cycle budget applies
-- instead, and an absolute cap stops a pathological tick either way.
local SLICE_CYCLES = 4000
local TIME_BUDGET_MS = 70
-- Six emulated frames per 100 ms tick (6 * 70224 = 421344 cycles):
-- real-time is 5.97 frames per tick, so the cap must allow at least
-- that or full speed is unreachable however fast the core runs (the
-- old 3-frame cap limited emulation to 30 fps). The 70 ms wall-clock
-- budget still stops a tick that runs long, slices stay at 4000 cycles
-- so input stays responsive, and with frame skipping most of those
-- frames cost core time only -- no render, no PNG encode.
local CYCLE_CAP = 421344
-- Frozen-clock budget: one whole frame per tick. The old 20,000-cycle
-- budget capped emulation at ~2.85 fps whenever millis() didn't
-- advance, and frame skipping cannot help there -- it saves render/
-- encode time, not cycles. One frame of core time per 100 ms tick is
-- the real-time pace divided by six; even a busy-waiting game (no
-- HALT fast-forward) spends well under the tick on core alone, and
-- input is still processed between ticks.
local FROZEN_BUDGET = 70224

local function effective_skip()
  if skip_mode == "auto" then return auto_skip end
  return skip_mode
end

-- Returns the number of emulated frames completed this tick, whether
-- any displayed frame actually redrew the framebuffer (render()
-- returns false for a static picture, in which case there is nothing
-- new to encode), and how many frames were displayed (not skipped).
-- The frame counters count emulated frames, not ticks with a completed
-- frame, so fps is the real emulated rate. Skipped frames are not
-- rendered at all: render() reads current VRAM/OAM/registers, so the
-- next displayed frame is exact, and the core's dirty flag stays set
-- across skipped frames until a displayed frame consumes it.
local function run_budgeted()
  local t0 = millis()
  local ran = 0
  local f0 = gb.frame_count()
  local rendered = false
  local ndisp = 0
  while ran < CYCLE_CAP do
    local ok, done = pcall(gb.run_cycles, SLICE_CYCLES)
    if not ok then emu_error(tostring(done)); return 0, false, 0 end
    ran = ran + (done or 0)
    if gb.frame_ready() then
      if since_display >= effective_skip() then
        since_display = 0
        ndisp = ndisp + 1
        -- Render deferred to the end of the tick (below): if several
        -- displayed frames complete in one tick, only the last picture
        -- is ever shown, so rendering the intermediates is pure waste
        -- (render is a large share of a displayed frame's cost). The
        -- dirty flag stays set until that one render consumes it.
        rendered = true
      else
        since_display = since_display + 1
      end
    end
    local now = millis()
    if now > t0 then
      if now - t0 >= TIME_BUDGET_MS then break end
    elseif ran >= FROZEN_BUDGET then
      break -- millis() frozen: fixed cycle budget, no wall clock
    end
  end
  if rendered then rendered = gb.render() end
  return gb.frame_count() - f0, rendered, ndisp
end

-- Button press bookkeeping (see MIN_PRESS_CYCLES). button_down stamps
-- the emulated cycle count; button_up releases immediately only if the
-- press has already lasted the minimum, otherwise it schedules the
-- release and the button stays down in the core. Releases are applied
-- in on_tick *after* the emulator has run, so the game gets to poll
-- the joypad with the button still down during that tick.
local function button_down(btn)
  if not gb then return end
  pending_release[btn] = nil
  if not press_since[btn] then press_since[btn] = gb.cycles() end
  gb.set_button(btn, true)
end

local function button_up(btn)
  if not gb then
    press_since[btn] = nil
    pending_release[btn] = nil
    return
  end
  local since = press_since[btn]
  if since and gb.cycles() - since < MIN_PRESS_CYCLES then
    pending_release[btn] = since + MIN_PRESS_CYCLES
  else
    pending_release[btn] = nil
    press_since[btn] = nil
    gb.set_button(btn, false)
  end
end

local function process_pending_releases()
  if not gb then return false end
  local now = gb.cycles()
  local changed = false
  for btn, at in pairs(pending_release) do
    if now >= at then
      pending_release[btn] = nil
      press_since[btn] = nil
      gb.set_button(btn, false)
      changed = true
    end
  end
  return changed
end

function on_tick()
  tick_count = tick_count + 1
  if screen ~= "play" or not gb or menu_open then return end
  local nframes, rendered, ndisp = run_budgeted()
  local highlight_changed = process_pending_releases()
  local invalidated = false
  if nframes > 0 then
    frames = frames + nframes
    fps_count = fps_count + nframes
    disp_frames = disp_frames + ndisp
    fps_disp_count = fps_disp_count + ndisp
    since_full = since_full + ndisp
    -- Encode when a displayed frame changed the picture, or when there
    -- is no image yet. A frame can complete before the game has drawn
    -- anything (2048's first VBlank fires before its first VRAM writes
    -- land), and the screen must still show something; the framebuffer
    -- is already the right picture in that case (blank until the first
    -- render, current afterwards), so encoding it is correct and cheap.
    -- Skipped frames never encode. Invalidate only when something
    -- visible changed -- a new picture, a highlight release, or the
    -- once-a-second status update below. Invalidating every tick
    -- spent the e-ink panel's scarce refreshes redrawing the same
    -- picture and status line up to 10x a second, competing with
    -- the displayed frames themselves. Button presses invalidate
    -- immediately in on_input, so highlight feedback stays prompt.
    local encoded = false
    if rendered or img == nil then encode_frame(); encoded = true end
    if encoded or highlight_changed then
      local full = since_full >= FULL_EVERY
      if full then since_full = 0 end
      invalidate(full); invalidated = true
    end
  elseif highlight_changed then
    invalidate(); invalidated = true
  end
  -- fps/battery/autosave on tick counts (10 ticks = ~1 s at 100 ms),
  -- not on millis(): see the note at the top of the file.
  if tick_count % 10 == 0 then
    fps = fps_count
    fps_count = 0
    fps_disp = fps_disp_count
    fps_disp_count = 0
    -- Auto frame skip, retuned after Super Mario Land read 7/1 fps
    -- (emulated/displayed) at skip 3: chasing real-time emulated fps
    -- is counterproductive when emulation is nowhere near target --
    -- it sacrifices displayed frames for emulated gains that never
    -- arrive, and a 1 fps picture feels slower however fast the game
    -- logic runs. So: cap the skip by emulated-rate band (<=1 below
    -- 20 fps, <=2 below 35), drop straight to the cap when the game
    -- slows (fast settle, no 1-per-second crawl), and only raise the
    -- skip when the projected displayed rate stays >= ~5 fps.
    -- Tick-counted fps is valid even if millis() is frozen, because
    -- the host calls on_tick on its own 100 ms timer either way.
    if skip_mode == "auto" then
      local cap = SKIP_MAX
      if fps < 20 then cap = 1
      elseif fps < 35 then cap = 2 end
      if auto_skip > cap then
        auto_skip = cap
      elseif fps < 45 and auto_skip < cap
        and fps_disp * (auto_skip + 1) >= 5 * (auto_skip + 2) then
        auto_skip = auto_skip + 1
      elseif fps > 58 and auto_skip > 0 then
        auto_skip = auto_skip - 1
      end
    end
    if not invalidated then invalidate() end -- status fps pair, 1/s
  end
  if tick_count % 300 == 0 then
    local ok, b = pcall(function() return ctx.device:battery() end)
    if ok and type(b) == "table" and type(b.percent) == "number" then batt_pct = b.percent end
  end
  if tick_count % 600 == 0 then
    save_battery_now()
  end
end

------------------------------------------------------------------ drawing

local function draw_zones()
  for _, z in ipairs(ZONES) do
    local pressed = false
    if touch_zone == z then pressed = true end
    -- press_since covers every input path (tap, hold, swipe, side key)
    -- for as long as the core button is actually down, including the
    -- minimum-duration tail after a quick tap.
    if press_since[z.btn] then pressed = true end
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
  -- Diagnostics on the play screen: emulated/displayed fps, frames
  -- completed, and tick count. If the game looks stuck, these say
  -- whether the emulator is advancing (f climbing), the tick is firing
  -- at all (t climbing), or the frame just never completes (f frozen
  -- while t climbs). The fps pair shows frame skipping at work:
  -- "24/8 fps" = 24 emulated frames a second, 8 of them displayed.
  local status = (rom_title or "Game Boy") .. "  " .. fps .. "/" ..
    fps_disp .. " fps  f" .. frames .. " t" .. tick_count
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
  ctext(240, MENU.y + 46, "frame " .. frames .. "  " .. fps .. "/" ..
    fps_disp .. " fps  tick " .. tick_count)
  for i, label in ipairs(MENU_ROWS) do
    local y = MENU_Y0 + (i - 1) * MENU_RH
    local text = label
    if i == 8 then
      text = img_mode == "gray1" and "Display: 1-bit (fast)"
        or "Display: 8-bit (smooth)"
    elseif i == 9 then
      if skip_mode == "auto" then
        text = "Frame skip: Auto (now " .. auto_skip .. ")"
      elseif skip_mode == 0 then
        text = "Frame skip: Off"
      else
        text = "Frame skip: " .. skip_mode
      end
    end
    g:rect(MENU.x + 16, y, MENU.w - 32, 48)
    ctext(240, y + 12, text)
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
  if down then button_down(btn) else button_up(btn) end
end

-- Momentary press for tap-only input: the host often reports a tap as a
-- bare tap-up with no gesture and no preceding "down" (the same behaviour
-- that made the ROM-list taps dead before the nil-gesture fix). A tap on
-- a control zone must still press the button, or Start/A taps on the play
-- screen do nothing at all and every game sits on its title screen
-- forever. The press is held for at least MIN_PRESS_CYCLES of emulated
-- time (button_up schedules the release), so the game's joypad poll is
-- guaranteed to see it however slowly the emulator is running.
local function press_momentary(btn)
  if btn == "menu" then
    menu_open = not menu_open
    invalidate()
    return
  end
  button_down(btn)
  button_up(btn)
  invalidate()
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
    press_since = {}
    pending_release = {}
    touch_zone = nil
    key_held = {}
    menu_open = false
    screen = "list"
    refresh_list()
  elseif idx == 7 then
    menu_open = false
    exit_app()
    return
  elseif idx == 8 then
    -- Display toggle: stays in the menu so the new label is visible
    -- immediately. The next rendered frame encodes in the new mode.
    img_mode = img_mode == "gray1" and "gray8" or "gray1"
    msg = img_mode == "gray1" and "Display: 1-bit (fast)"
      or "Display: 8-bit (smooth)"
  elseif idx == 9 then
    -- Frame skip cycle: Auto -> Off -> 1 -> 2 -> 3 -> Auto. Stays in
    -- the menu like Display; persisted in ctx.state so the choice
    -- survives leaving the app. since_display resets so the new
    -- cadence starts with a displayed frame, not a long skip.
    if skip_mode == "auto" then skip_mode = 0
    elseif skip_mode >= SKIP_MAX then skip_mode = "auto"
    else skip_mode = skip_mode + 1 end
    since_display = 0
    S.skip_mode = skip_mode
    pcall(ctx.save_state)
    if skip_mode == "auto" then msg = "Frame skip: Auto"
    elseif skip_mode == 0 then msg = "Frame skip: Off"
    else msg = "Frame skip: " .. skip_mode end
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
  if st == "down" then
    -- Side buttons send more than one "down" per press: ignore a repeat
    -- while the key is already held. The old 250 ms wall-clock dedupe
    -- broke completely if ctx.clock:millis() didn't advance — then every
    -- later press of the same key was deduped forever (now - last == 0).
    if key_held[key] then return true end
    local btn = key
    if key == "ok" then btn = "a" end
    if btn == "up" or btn == "down" or btn == "left" or btn == "right" or btn == "a" then
      button_down(btn)
      key_held[key] = btn
      invalidate()
    end
  elseif st == "up" then
    local btn = key_held[key]
    if btn then button_up(btn) end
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
    local was_touch = touch_zone ~= nil
    if touch_zone then press_button(touch_zone.btn, false); touch_zone = nil end
    local gs = ev.gesture
    if gs == "swipe_left" or gs == "swipe_right" or gs == "swipe_up" or gs == "swipe_down" then
      local dir = gs:sub(7) -- "left" / "right" / "up" / "down"
      press_momentary(dir)
    elseif not was_touch and (gs == nil or gs == "tap") then
      -- Tap-up with no preceding "down": the host reports plain taps
      -- this way. Without this branch a tap on Start/A/D-pad did
      -- nothing at all on the device, and games sat on their title
      -- screens forever waiting for a button press that never arrived.
      local z = zone_at(ev.x, ev.y)
      if z then press_momentary(z.btn) end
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
  -- Restore the frame-skip choice (default Auto). Only the exact
  -- values the menu writes are accepted; anything else is Auto.
  if S.skip_mode == "auto" or S.skip_mode == 0 or S.skip_mode == 1
    or S.skip_mode == 2 or S.skip_mode == 3 then
    skip_mode = S.skip_mode
  else
    skip_mode = "auto"
  end
  pcall(function() ctx:set_tick(TICK_MS) end)
  refresh_list()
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
    ticks = function() return tick_count end,
    frames = function() return frames end,
    disp_frames = function() return disp_frames end,
    skip_mode = function() return skip_mode end,
    auto_skip = function() return auto_skip end,
    eff_skip = function() return effective_skip() end,
    since_full = function() return since_full end,
  }
end
