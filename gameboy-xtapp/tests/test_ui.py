#!/usr/bin/env python3
"""PC smoke test for the bundled index.lua with a mocked ctx/g host.

Exercises: on_load, ROM list, tap-to-load, tick loop + PNG frame output,
on-screen A button, physical keys, menu (save/load state, change ROM),
battery save on leave, and split-ROM (.rominfo) loading. Run:
  /tmp/luatest-venv/bin/python tests/test_ui.py
"""
import os
import subprocess
import sys

sys.path.insert(0, "tools")
from lupa import lua55
from make_test_rom import Asm, build as build_test_rom

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAILURES = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  -- {detail}"))
    if not cond:
        FAILURES.append(name)


MOCK_LUA = r"""
FILES = {}
FFILES = {}   -- ctx.files (AppFiles/gameboy) contents
TEXTLOG = {}
IMGLOG = {}
LAST_PNG = nil
QUIT_CALLED = false
_NOW = 1000
_FREEZE_CLOCK = false

local storage = {}
function storage:list()
  local t = {}
  for k in pairs(FILES) do t[#t + 1] = k end
  return t
end
function storage:read(n) return FILES[n] end
function storage:write(n, d) FILES[n] = d return true end
function storage:size(n)
  local f = FILES[n]
  if f then return #f end
  return nil
end
function storage:exists(n) return FILES[n] ~= nil end

-- ctx.files: same verbs, chunked reads (name, off, len).
local files = {}
files.path = "/AppFiles/gameboy"
function files:list()
  local t = {}
  for k in pairs(FFILES) do t[#t + 1] = k end
  return t
end
function files:read(n, off, len)
  local f = FFILES[n]
  if not f then return nil end
  off = off or 0
  len = len or 65536
  return f:sub(off + 1, off + len)
end
function files:write(n, d) FFILES[n] = d return true end
function files:size(n)
  local f = FFILES[n]
  if f then return #f end
  return nil
end
function files:exists(n) return FFILES[n] ~= nil end

-- Minimal flat-JSON decoder (enough for .rominfo files).
local function json_decode(s)
  local t = {}
  for k, v in s:gmatch('"([^"]+)"%s*:%s*"([^"]*)"') do t[k] = v end
  for k, v in s:gmatch('"([^"]+)"%s*:%s*(%-?%d+)') do t[k] = tonumber(v) end
  return t
end

ctx = {
  state = {},
  storage = storage,
  files = files,
  clock = {
    -- FREEZE_CLOCK simulates a host whose millis() never advances
    -- (several timers silently broke on the device when it didn't).
    millis = function() if _FREEZE_CLOCK then return _NOW end
      _NOW = _NOW + 16 return _NOW end,
    now = function() return { epoch_sec = 1000 } end,
  },
  image = {
    decode = function(_, s)
      LAST_PNG = s
      return { width = 160, height = 144, release = function() end }
    end,
  },
  fonts = { medium = { measure = function(_, s) return 13 * #s end } },
  device = { battery = function() return { percent = 80 } end },
  dialog = { toast = function(_, s) end, confirm = function() end },
  json = { decode = function(_, s) return json_decode(s) end,
           encode = function(_, v) return "{}" end },
  set_tick = function(_, ms) end,
  quit = function() QUIT_CALLED = true end,
  invalidate = function(_, f) end,
  save_state = function() end,
  gc = {},
}
g = {
  clear = function() end,
  text = function(_, x, y, s) TEXTLOG[#TEXTLOG + 1] = s end,
  rect = function() end,
  line = function() end,
  polyline = function() end,
  image = function(_, im, x, y, o) IMGLOG[#IMGLOG + 1] = { im = im, x = x, y = y } end,
}
__TEST = {}

-- Observation helpers for the Python driver (avoid lupa table iteration).
function TEXTS() return table.concat(TEXTLOG, "\n") end
function CLEAR_TEXT() TEXTLOG = {} end
function IMGCOUNT() return #IMGLOG end
function FILEHAS(n) return FILES[n] ~= nil end
function CLEAR_FILES() FILES = {} end
function CLEAR_FFILES() FFILES = {} end
function FILELEN(n) local f = FILES[n] return f and #f or -1 end
function FILEBYTE(n, i) local f = FILES[n] return f and string.byte(f, i) or -1 end
function TAP(x, y)
  on_input(nil, { type = "pointer", phase = "up", gesture = "tap", x = x, y = y })
end
-- A plain tap-up with NO gesture field: this is what the host reports for
-- a normal tap as often as gesture="tap" (see Dictionary / Ink Home).
function TAPNIL(x, y)
  on_input(nil, { type = "pointer", phase = "up", x = x, y = y })
end
function RESUME() on_resume() end
function PRESS(x, y)
  on_input(nil, { type = "pointer", phase = "down", x = x, y = y })
  on_input(nil, { type = "pointer", phase = "up", x = x, y = y })
end
function PDOWN(x, y)
  on_input(nil, { type = "pointer", phase = "down", x = x, y = y })
end
function PUP(x, y)
  on_input(nil, { type = "pointer", phase = "up", x = x, y = y })
end
function KEY(k, ph)
  on_input(nil, { type = "key", key = k, phase = ph })
end
function TICKS(n) for _ = 1, n do on_tick() end end
"""


def build_mbc1_battery_rom():
    a = Asm()
    a.ld_a_n(0x0A)
    a.ld_nn_a(0x0000)          # RAM enable
    a.ld_a_n(0x55)
    a.ld_nn_a(0xA000)          # write ERAM
    a.halt()
    a.resolve()
    rom = bytearray(0x8000)
    rom[0x100] = 0x00
    rom[0x101:0x104] = bytes([0xC3, 0x50, 0x01])
    rom[0x134:0x140] = b"BATT"
    rom[0x147] = 0x03          # MBC1+RAM+BATTERY
    rom[0x148] = 0x00
    rom[0x149] = 0x01          # 2 KB RAM
    rom[0x150:0x150 + len(a.code)] = a.code
    x = 0
    for i in range(0x134, 0x14D):
        x = (x - rom[i] - 1) & 0xFF
    rom[0x14D] = x
    return bytes(rom)


def main():
    subprocess.run([sys.executable, "gameboy/bundle.py"], check=True, cwd=HERE,
                   capture_output=True)
    rt = lua55.LuaRuntime(encoding=None)
    rt.execute(MOCK_LUA)
    index = open(os.path.join(HERE, "gameboy", "index.lua"), encoding="utf-8").read()
    rt.execute(index)

    test_rom = build_test_rom()
    rt.globals()[b"FILES"][b"test.gb"] = test_rom

    api = rt.eval("__TEST.api")
    ctx = rt.globals()[b"ctx"]
    g = rt.globals()[b"g"]
    ev = rt.eval

    # --- on_load: list screen, one ROM listed
    ev("on_load")(ctx)
    ev("on_draw")(None, g)
    check("list screen draws title", b"Game Boy" in ev("TEXTS")(),
          ev("TEXTS")()[:200])
    check("one ROM listed", len(api[b"roms"]()) == 1, f"got {len(api[b"roms"]())}")

    # --- tap the ROM row -> play screen, ticks produce a valid PNG frame
    ev("TAP")(100, 110)
    check("tap loads ROM (play screen)", api[b"screen"]() == b"play", str(api[b"screen"]()))
    ev("TICKS")(30)
    ev("on_draw")(None, g)
    png = rt.globals()[b"LAST_PNG"]
    check("frame PNG produced", png is not None and len(png) > 1000,
          f"len={None if png is None else len(png)}")
    if png:
        open("/tmp/ui_frame.png", "wb").write(png)
        r = subprocess.run(["python3", "-c",
                            "from PIL import Image; im=Image.open('/tmp/ui_frame.png'); px=im.load(); "
                            "vals=sorted({px[x,y] for y in range(144) for x in range(160)}); "
                            "print(im.size == (160, 144) and px[0,0] == 0 and vals in ([0, 255], [0, 85, 170, 255]))"],
                           capture_output=True, text=True)
        # 1-bit default dithers to {0, 255}; 8-bit gives {0, 85, 170, 255}.
        # Either way the frame is the test pattern: 160x144, solid black
        # row 0 (shade 3, darkest -- GB shade 0 is lightest), and both
        # black and white present (checker row).
        check("frame PNG is the test pattern", r.stdout.strip() == "True",
              r.stdout.strip() or r.stderr.strip())
    check("on_draw paints the image", ev("IMGCOUNT")() >= 1, f"imgcount={ev('IMGCOUNT')()}")

    # --- on-screen A button: hold it down across ticks, game sees it (0xC001 == 1)
    ev("PDOWN")(414, 598)
    ev("TICKS")(10)
    gb = api[b"gb"]()
    check("A button reaches the game", gb.read(0xC001) == 1, f"got {gb.read(0xC001)}")
    ev("PUP")(414, 598)

    # --- tap-up-only Start press reaches the game (device regression):
    # the host reports a plain tap as tap-up with NO gesture and no
    # preceding "down", and the old play-screen handler only pressed
    # buttons on "down", so Start/A taps did nothing and games sat on
    # their title screens. Start zone is x=160..260, y=740..784.
    # The test ROM selects the buttons group the way real games do
    # (writing 0x10 to JOYP: P15 low), so 0xFF00 reads 0xD7 while Start
    # is held, 0xDF when released. (Core and test ROM once shared the
    # swapped selection value 0x20, hiding scrambled buttons on device;
    # see tests/test_input.py.)
    ev("TAPNIL")(210, 762)  # Start, no gesture field
    ev("TICKS")(1)
    check("tap-up Start reaches the game", gb.read(0xFF00) == 0xD7,
          f"got 0x{gb.read(0xFF00):02X}")
    ev("TICKS")(10)  # release after the minimum press duration
    # (2 emulated frames of cycles; at 20,000 cycles/tick that is ~8
    # ticks -- the old ~2-tick release could end before the game's
    # once-per-frame joypad poll ever saw the press)
    check("tap-up Start releases", gb.read(0xFF00) == 0xDF,
          f"got 0x{gb.read(0xFF00):02X}")

    # --- slicing progress + diagnostics: frames and ticks advance, and
    # the play screen shows them (f/t counters) so a stuck game can be
    # told apart from a dead tick on the device.
    check("sliced frames advance", api[b"frames"]() >= 1, f"got {api[b'frames']()}")
    check("tick counter advances", api[b"ticks"]() >= 30, f"got {api[b'ticks']()}")
    ev("CLEAR_TEXT")()
    ev("on_draw")(None, g)
    texts = ev("TEXTS")()
    check("status line shows fps", b"fps" in texts, texts[:200])
    check("status line shows frame/tick diagnostics",
          f"f{api[b'frames']()} t{api[b'ticks']()}".encode() in texts, texts[:200])

    # --- physical keys: ok = A, up = D-pad (no crash)
    ev("KEY")(b"ok", b"down")
    ev("KEY")(b"ok", b"up")
    ev("KEY")(b"up", b"down")
    ev("KEY")(b"up", b"up")
    check("physical keys handled", True)

    # --- frozen clock must not kill the side keys (device regression):
    # the old 250 ms wall-clock dedupe compared millis() values, so with
    # a frozen clock every repeat press of a key was deduped forever.
    rt.globals()[b"_FREEZE_CLOCK"] = True
    ev("KEY")(b"ok", b"down")
    ev("TICKS")(1)
    check("frozen clock: first A press works", gb.read(0xFF00) == 0xDE,
          f"got 0x{gb.read(0xFF00):02X}")
    ev("KEY")(b"ok", b"up")
    ev("TICKS")(10)  # minimum press duration (2 emulated frames) elapses
    check("frozen clock: A releases", gb.read(0xFF00) == 0xDF,
          f"got 0x{gb.read(0xFF00):02X}")
    ev("KEY")(b"ok", b"down")
    ev("TICKS")(1)
    check("frozen clock: repeat A press works", gb.read(0xFF00) == 0xDE,
          f"got 0x{gb.read(0xFF00):02X}")
    ev("KEY")(b"ok", b"up")
    rt.globals()[b"_FREEZE_CLOCK"] = False

    # --- menu: tap Menu zone, then Save state, Load state, Change ROM
    # Menu rows: y0=180, row height 54 (9 rows since Frame skip
    # joined). Row 2 Save state centre y=258,
    # row 3 Load state y=312, row 6 Change ROM y=474, row 7 Exit y=528.
    ev("CLEAR_TEXT")()
    ev("PRESS")(370, 762)  # Menu button
    ev("on_draw")(None, g)
    check("menu draws", b"Save state" in ev("TEXTS")(), ev("TEXTS")()[:300])
    check("menu has Exit app row", b"Exit app" in ev("TEXTS")(), ev("TEXTS")()[:300])
    ev("TAP")(240, 258)   # Save state row (row 2)
    check("save state written", ev("FILEHAS")(b"test.state"),
          f"len={ev('FILELEN')(b'test.state')}")
    ev("PRESS")(370, 762)  # reopen menu
    ev("TAP")(240, 312)   # Load state row (row 3)
    check("load state handled", api[b"screen"]() == b"play", str(api[b"screen"]()))
    ev("PRESS")(370, 762)  # reopen menu
    ev("TAP")(240, 474)   # Change ROM row (row 6)
    check("change ROM returns to list", api[b"screen"]() == b"list", str(api[b"screen"]()))

    # --- menu Exit row calls ctx:quit() (the X4 Pro has no Back button)
    ev("TAP")(100, 110)  # reload the ROM
    check("ROM reloads for exit test", api[b"screen"]() == b"play", str(api[b"screen"]()))
    ev("PRESS")(370, 762)  # open menu
    ev("TAP")(240, 528)   # Exit app row (row 7)
    check("menu Exit calls quit", rt.globals()[b"QUIT_CALLED"] is True)
    # back to the list for the remaining checks
    ev("PRESS")(370, 762)  # open menu again
    ev("TAP")(240, 474)   # Change ROM row (row 6)
    check("back on list after exit test", api[b"screen"]() == b"list", str(api[b"screen"]()))

    # --- menu row 8: Display toggle (1-bit is the default, 8-bit on tap)
    # Row 8 centre y=582 (MENU_Y0=180, row height 54, row 8 at 558..606).
    check("display defaults to 1-bit", api[b"img_mode"]() == b"gray1",
          str(api[b"img_mode"]()))
    ev("TAP")(100, 110)  # reload the ROM
    check("ROM reloads for display test", api[b"screen"]() == b"play", str(api[b"screen"]()))
    ev("PRESS")(370, 762)  # open menu
    ev("CLEAR_TEXT")()
    ev("on_draw")(None, g)
    check("menu shows Display row", b"Display: 1-bit" in ev("TEXTS")(),
          ev("TEXTS")()[:300])
    ev("TAP")(240, 582)  # Display row (row 8)
    check("display toggles to 8-bit", api[b"img_mode"]() == b"gray8",
          str(api[b"img_mode"]()))
    ev("CLEAR_TEXT")()
    ev("on_draw")(None, g)
    check("menu stays open with 8-bit label", b"Display: 8-bit" in ev("TEXTS")(),
          ev("TEXTS")()[:300])
    ev("TAP")(240, 582)  # toggle back
    check("display toggles back to 1-bit", api[b"img_mode"]() == b"gray1",
          str(api[b"img_mode"]()))
    ev("TAP")(240, 204)  # Resume row (row 1) closes the menu
    check("display still 1-bit after menu close", api[b"img_mode"]() == b"gray1",
          str(api[b"img_mode"]()))
    # Back to the list: the sections below assume the list screen.
    ev("PRESS")(370, 762)  # open menu
    ev("TAP")(240, 474)   # Change ROM row (row 6)
    check("back on list after display test", api[b"screen"]() == b"list", str(api[b"screen"]()))

    # --- empty list is diagnostic; Refresh and Exit are real boxed
    # buttons at y=664..720 (80 px bottom margin), not edge text.
    # Refresh is x=16..232, Exit x=248..464.
    ev("CLEAR_FILES")()
    api[b"refresh_list"]()
    ev("CLEAR_TEXT")()
    ev("on_draw")(None, g)
    texts = ev("TEXTS")()
    check("empty list shows folder", b"XTApps/gameboy/files/" in texts, texts[:400])
    check("empty list shows second folder", b"AppFiles/gameboy/" in texts, texts[:400])
    check("empty list shows count 0", b"Files in these folders: 0" in texts, texts[:400])
    check("empty list names extensions", b".gb" in texts and b".rominfo" in texts
          and b".gbc" in texts, texts[:400])
    check("empty list names no-spaces rule", b"No spaces" in texts, texts[:400])
    check("empty list names 256 KB limit", b"256 KB" in texts, texts[:400])
    check("refresh button drawn", b"Refresh list" in texts, texts[:400])
    check("exit button drawn", b"Exit" in texts, texts[:400])
    # non-matching files are counted and named, so a wrong copy is visible
    rt.globals()[b"FILES"][b"notes.zip"] = b"fake-zip"
    api[b"refresh_list"]()
    check("storage total counts non-ROMs", api[b"storage_total"]() == 1,
          f"got {api[b'storage_total']()}")
    ev("CLEAR_TEXT")()
    ev("on_draw")(None, g)
    texts = ev("TEXTS")()
    check("empty list shows count 1", b"Files in these folders: 1" in texts, texts[:400])
    check("empty list names seen files", b"notes.zip" in texts, texts[:400])
    # tapping the old edge zone (y=730) must NOT refresh; the buttons do.
    # The host often reports a plain tap with gesture == nil, so the
    # nil-gesture tap must refresh too (this was the real device bug).
    rt.globals()[b"FILES"][b"test.gb"] = test_rom
    check("no refresh before tap", len(api[b"roms"]()) == 0, f"got {len(api[b'roms']())}")
    ev("TAP")(124, 730)  # below the Refresh button
    check("old edge zone does not refresh", len(api[b"roms"]()) == 0,
          f"got {len(api[b'roms']())}")
    ev("TAPNIL")(124, 692)  # centre of Refresh button, no gesture field
    check("nil-gesture tap refreshes list", len(api[b"roms"]()) == 1,
          f"got {len(api[b'roms']())}")
    # on_resume rescans: a file added while the app was suspended shows
    # up on return without any tap.
    rt.globals()[b"FILES"][b"batt.gb"] = build_mbc1_battery_rom()
    ev("RESUME")()
    check("on_resume rescans list", len(api[b"roms"]()) == 2, f"got {len(api[b'roms']())}")
    # Exit button on the list screen calls ctx:quit()
    rt.globals()[b"QUIT_CALLED"] = False
    ev("TAP")(356, 692)  # centre of the Exit button (248..464)
    check("list Exit button calls quit", rt.globals()[b"QUIT_CALLED"] is True)
    # .gbc files are listed (dual-mode ones load in DMG mode)
    rt.globals()[b"FILES"][b"dual.gbc"] = test_rom  # same bytes, .gbc name
    api[b"refresh_list"]()
    check("gbc ROM listed", len(api[b"roms"]()) == 3, f"got {len(api[b'roms']())}")
    ok = api[b"load_rom"](b"dual.gbc")
    check("dual-mode gbc loads as DMG", ok is True, str(ok))
    # CGB-only ROMs are rejected with a clear message
    cgb_rom = bytearray(test_rom)
    cgb_rom[0x143] = 0xC0
    x = 0
    for i in range(0x134, 0x14D):
        x = (x - cgb_rom[i] - 1) & 0xFF
    cgb_rom[0x14D] = x
    rt.globals()[b"FILES"][b"cgb.gbc"] = bytes(cgb_rom)
    api[b"refresh_list"]()
    ok = api[b"load_rom"](b"cgb.gbc")
    # a failed load returns (false, message), which lupa gives as a tuple
    check("CGB-only ROM rejected", isinstance(ok, tuple) and ok[0] is False
          and b"CGB-only" in ok[1], str(ok))
    # ROMs in ctx.files (AppFiles/gameboy) are listed too
    rt.globals()[b"FFILES"][b"fileside.gb"] = test_rom
    api[b"refresh_list"]()
    check("files-folder ROM listed", len(api[b"roms"]()) == 5, f"got {len(api[b'roms']())}")
    ok = api[b"load_rom"](b"fileside.gb", b"files")
    check("files-folder ROM loads", ok is True, str(ok))
    # clean up the extra ROMs so the battery/split sections below see
    # only the files they add themselves
    ev("CLEAR_FILES")()
    ev("CLEAR_FFILES")()
    api[b"refresh_list"]()

    # --- battery ROM: load, run, on_leave writes .sav with 0x55
    rt.globals()[b"FILES"][b"test.gb"] = test_rom
    rt.globals()[b"FILES"][b"batt.gb"] = build_mbc1_battery_rom()
    api[b"refresh_list"]()
    check("battery ROM listed", len(api[b"roms"]()) == 2, f"got {len(api[b"roms"]())}")
    ok = api[b"load_rom"](b"batt.gb")
    check("battery ROM loads", ok is True, str(ok))
    ev("TICKS")(10)
    ev("on_leave")()
    check("battery save written on leave", ev("FILEHAS")(b"batt.sav") and ev("FILELEN")(b"batt.sav") == 2048,
          f"len={ev('FILELEN')(b'batt.sav')}")
    check("battery save content", ev("FILEBYTE")(b"batt.sav", 1) == 0x55,
          f"first={ev('FILEBYTE')(b'batt.sav', 1)}")

    # --- split ROM: split the test ROM into bank files + .rominfo, load it
    os.makedirs("/tmp/split_out", exist_ok=True)
    open("/tmp/test_split.gb", "wb").write(test_rom)
    r = subprocess.run([sys.executable, "tools/split_rom.py", "/tmp/test_split.gb", "/tmp/split_out"],
                       check=True, cwd=HERE, capture_output=True, text=True)
    print(r.stdout.strip())
    for fn in sorted(os.listdir("/tmp/split_out")):
        rt.globals()[b"FILES"][fn.encode()] = open(os.path.join("/tmp/split_out", fn), "rb").read()
    api[b"refresh_list"]()
    check("split ROM listed", len(api[b"roms"]()) == 3, f"got {len(api[b"roms"]())}")
    ok = api[b"load_rom"](b"test_split.rominfo")
    check("split ROM loads", ok is True, str(ok))
    check("split ROM is play screen", api[b"screen"]() == b"play", str(api[b"screen"]()))
    ev("TICKS")(20)
    gb2 = api[b"gb"]()
    check("split ROM runs (frame counter)", gb2.read(0xC000) >= 1, f"got {gb2.read(0xC000)}")

    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILURES: {FAILURES}")
        sys.exit(1)
    print("ALL UI TESTS PASSED")


if __name__ == "__main__":
    main()
