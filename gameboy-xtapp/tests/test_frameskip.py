#!/usr/bin/env python3
"""Frame-skipping + APU-stub tests (16 Dec 2026).

Frame skipping is on by default (Auto): only every (skip+1)th emulated
frame is rendered/PNG-encoded/displayed, because render+encode is most
of the per-frame cost. The core still runs every frame. What must hold:

1. Equivalence: skipping renders must not change game state. A ROM run
   rendering every frame and the same ROM rendering every 2nd/4th frame
   (same inputs) must agree on frame count, cycle count and the exact
   picture at every displayed frame. (render() reads current
   VRAM/OAM/registers and the dirty flag stays set across skipped
   frames, so a displayed frame is exact -- this test pins that.)
2. Cadence: with a fixed skip of 2, displayed frames are ~1/3 of
   emulated frames and PNG encodes never exceed displayed frames.
3. Auto: starts at skip 1, caps the skip by emulated-rate band
   (<=1 below 20 emulated fps, <=2 below 35) with a ~5 fps displayed
   floor, falls to 0 when fast, never leaves 0..3. (The first Auto
   chased 45-58 emulated fps and maxed the skip on slow games:
   Super Mario Land read 7/1 fps at skip 3 on device, 16 Dec 2026.)
   The controller is tick-counted, so it works with a frozen clock.
6. Host-refresh economy: invalidate only on a new picture / highlight
   / 1 s status, full refresh every 30 *displayed* frames (not
   emulated -- at skip 3 that fired every ~8 displayed frames), and
   render at most once per tick.
7. A synthetic busy-wait ROM (LY polling, 40 sprites, window status
   bar, scrolling, per-frame VRAM streaming -- the Super Mario Land
   shape, no copyrighted ROM) runs identically with/without skipping
   and Auto keeps its displayed rate at ~half its emulated rate.
4. Menu: Frame skip row cycles Auto -> Off -> 1 -> 2 -> 3 -> Auto,
   persists in ctx.state, and is restored on relaunch.
5. Input through the real UI path still works with skipping on
   (tap Start on 2048's title, highlight shows immediately), and the
   status line shows emulated/displayed fps.

APU: the host has no audio API, so the core does no channel simulation
at all -- writes to $FF10-$FF26 are ignored, reads return $FF (NR52
therefore reads APU-on + all channels on), wave RAM $FF30-$FF3F is
plain storage. Pinned here so nobody "optimises" it back into existence
or breaks the register behaviour games can observe.

Run: /tmp/luatest-venv/bin/python tests/test_frameskip.py
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(HERE)
sys.path.insert(0, "tools")
sys.path.insert(0, "tests")
from lupa import lua55
from make_test_rom import build as build_test_rom
from synth_rom import synth_rom
import test_ui
from test_input import UI, ZONE, make_gb, RT

FAILURES = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  -- {detail}"))
    if not cond:
        FAILURES.append(name)


# ---------------------------------------------------------------- APU stub

def test_apu_stub():
    gb = make_gb(build_test_rom())
    # Writes across the whole APU register range are accepted (ignored).
    for addr in range(0xFF10, 0xFF27):
        gb.write(addr, 0x5A)
    check("apu: $FF10-$FF26 read back $FF",
          all(gb.read(a) == 0xFF for a in range(0xFF10, 0xFF27)),
          "got " + ",".join(f"{gb.read(a):02X}" for a in range(0xFF10, 0xFF27)))
    check("apu: NR52 reads APU-on + all channels on ($FF)",
          gb.read(0xFF26) == 0xFF, f"got 0x{gb.read(0xFF26):02X}")
    # Turning the APU "off" via NR52 changes nothing observable.
    gb.write(0xFF26, 0x00)
    check("apu: NR52 write 0x00 still reads $FF",
          gb.read(0xFF26) == 0xFF, f"got 0x{gb.read(0xFF26):02X}")
    # Wave RAM is plain storage: games write samples and read them back.
    for i in range(16):
        gb.write(0xFF30 + i, 0x10 + i)
    check("apu: wave RAM $FF30-$FF3F stored and read back",
          all(gb.read(0xFF30 + i) == 0x10 + i for i in range(16)),
          "wave RAM mismatch")
    # No per-cycle simulation: running frames after heavy APU writes
    # behaves exactly like running them without (same cycles/frames).
    rom = open("tests/roms/tuff.gb", "rb").read()
    a, b = make_gb(rom), make_gb(rom)
    for _ in range(120):
        a.run_frame()
        for addr in range(0xFF10, 0xFF27):
            b.write(addr, 0xFF)
        b.run_frame()
    check("apu: APU writes do not perturb emulation",
          a.frame_count() == b.frame_count() and a.cycles() == b.cycles(),
          f"a f{a.frame_count()} c{a.cycles()}  b f{b.frame_count()} c{b.cycles()}")


# ---------------------------------------------------------------- equivalence

INPUT_SCRIPT = [(60, "start"), (120, "a"), (180, "left"), (210, "right"),
                (240, "a"), (300, "down")]


def fb_hash(gb):
    return RT.eval("function(gb) local h = 0 "
                   "for i = 1, 23040 do h = (h * 31 + gb.fb[i]) % 1000000007 end "
                   "return h end")(gb)


def run_with_skip(rom, skip, frames=360, record_all=False):
    """Run `frames` emulated frames, rendering only displayed ones
    (same cadence rule as main.lua). Returns (hashes at displayed
    frames by frame number, final frame_count, final cycles)."""
    gb = make_gb(rom)
    script = dict(INPUT_SCRIPT)
    held = {}
    hashes = {}
    since = 0
    for f in range(1, frames + 1):
        if f in script:
            gb.set_button(script[f].encode(), True)
            held[script[f]] = f + 10
        for btn, rel in list(held.items()):
            if f >= rel:
                gb.set_button(btn.encode(), False)
                del held[btn]
        gb.run_frame()
        if since >= skip:
            since = 0
            # Only record frames where render() actually redrew: on an
            # LCD-off or unchanged frame render() returns false and the
            # framebuffer keeps the previous picture in BOTH runs (the
            # app likewise keeps showing the previous image) -- with
            # skipping that stale picture is simply one displayed frame
            # older. Every frame that does redraw must match exactly.
            # Keyed by loop iteration, not gb.frame_count(): during
            # LCD-off periods frame_count repeats across run_frame
            # calls and dict keys would collide.
            if gb.render() or record_all:
                hashes[f] = fb_hash(gb)
        else:
            since += 1
    return hashes, gb.frame_count(), gb.cycles()


def test_equivalence():
    for name, fn in [("2048", "2048.gb"), ("Tuff", "tuff.gb")]:
        rom = open(f"tests/roms/{fn}", "rb").read()
        base, base_f, base_c = run_with_skip(rom, 0, record_all=True)
        for skip in (1, 3):
            hashes, fcount, cycles = run_with_skip(rom, skip)
            same_pic = all(base[k] == v for k, v in hashes.items())
            check(f"equiv {name} skip{skip}: displayed pictures identical",
                  same_pic and len(hashes) > 50,
                  f"{len(hashes)} displayed frames compared")
            check(f"equiv {name} skip{skip}: frame/cycle counts identical",
                  fcount == base_f and cycles == base_c,
                  f"f{fcount}/{base_f} c{cycles}/{base_c}")


# ---------------------------------------------------------------- UI helpers

def make_ui(rom_name, rom_bytes, state=None, freeze_clock=False):
    """Like test_input.UI but with a preset ctx.state (relaunch) and an
    encode counter patched into the mock image decoder."""
    subprocess.run([sys.executable, "gameboy/bundle.py"], check=True,
                   cwd=HERE, capture_output=True)
    rt = lua55.LuaRuntime(encoding=None)
    rt.execute(test_ui.MOCK_LUA)
    rt.execute("""
      ENCODES = 0
      INV = 0
      INVFULL = 0
      local _inv = ctx.invalidate
      ctx.invalidate = function(self, f)
        INV = INV + 1
        if f == "full" then INVFULL = INVFULL + 1 end
        return _inv(self, f)
      end
      local _decode = ctx.image.decode
      ctx.image.decode = function(self, s)
        ENCODES = ENCODES + 1
        return _decode(self, s)
      end
      function FBHASH(gb)
        local h = 0
        for i = 1, 23040 do h = (h * 31 + gb.fb[i]) % 1000000007 end
        return h
      end
      RECTN = 0
      CANVAS = {
        clear = function() end, text = function() end,
        rect = function() RECTN = RECTN + 1 end,
        line = function() end, image = function() end,
      }
    """)
    if state is not None:
        tbl = rt.eval("function() return {} end")()
        for k, v in state.items():
            tbl[k] = v
        rt.globals()[b"ctx"][b"state"] = tbl
    rt.execute(open("gameboy/index.lua", encoding="utf-8").read())
    rt.globals()[b"FILES"][rom_name.encode()] = rom_bytes
    if freeze_clock:
        rt.globals()[b"_FREEZE_CLOCK"] = True
    api = rt.eval("__TEST.api")
    rt.eval("on_load")(rt.globals()[b"ctx"])
    rt.eval("TAP")(100, 110)
    assert api[b"screen"]() == b"play", api[b"screen"]()
    return rt, api


def tap_menu_row(rt, row):
    """Open the menu (if needed by caller) and tap a 1-based row.
    Rows: MENU_Y0=180, height 54, centre y = 180 + (row-1)*54 + 24."""
    rt.eval("TAP")(240, 180 + (row - 1) * 54 + 24)


def open_menu(rt):
    rt.eval("PRESS")(370, 762)


# ---------------------------------------------------------------- UI tests

def test_menu_and_persistence():
    rom = build_test_rom()
    rt, api = make_ui("test.gb", rom)
    check("skip: default mode is Auto", api[b"skip_mode"]() == b"auto",
          str(api[b"skip_mode"]()))
    check("skip: Auto starts at skip 1", api[b"auto_skip"]() == 1,
          f"got {api[b'auto_skip']()}")
    open_menu(rt)
    rt.eval("CLEAR_TEXT")()
    rt.eval("on_draw")(None, rt.globals()[b"g"])
    check("skip: menu shows Frame skip Auto row",
          b"Frame skip: Auto" in rt.eval("TEXTS")(), rt.eval("TEXTS")()[:400])
    expect = [(0, b"Frame skip: Off"), (1, b"Frame skip: 1"),
              (2, b"Frame skip: 2"), (3, b"Frame skip: 3"),
              (b"auto", b"Frame skip: Auto")]
    for want, label in expect:
        tap_menu_row(rt, 9)
        rt.eval("CLEAR_TEXT")()
        rt.eval("on_draw")(None, rt.globals()[b"g"])
        check(f"skip: menu cycles to {label.decode()}",
              api[b"skip_mode"]() == want and label in rt.eval("TEXTS")(),
              f"mode={api[b'skip_mode']()} texts={rt.eval('TEXTS')()[:200]}")
        check(f"skip: mode {want} persisted in ctx.state",
              rt.globals()[b"ctx"][b"state"][b"skip_mode"] == want,
              f"state={rt.globals()[b'ctx'][b'state'][b'skip_mode']}")
    # Relaunch with a saved fixed skip: restored before first frame.
    rt2, api2 = make_ui("test.gb", rom, state={b"skip_mode": 2})
    check("skip: saved mode restored on relaunch",
          api2[b"skip_mode"]() == 2 and api2[b"eff_skip"]() == 2,
          f"mode={api2[b'skip_mode']()}")
    # Garbage in state falls back to Auto.
    rt3, api3 = make_ui("test.gb", rom, state={b"skip_mode": b"banana"})
    check("skip: invalid saved mode falls back to Auto",
          api3[b"skip_mode"]() == b"auto", f"mode={api3[b'skip_mode']()}")


def test_cadence():
    """Fixed skip 2 on an animated game: displayed ~= emulated/3,
    encodes never exceed displayed frames."""
    rom = open("tests/roms/tuff.gb", "rb").read()
    rt, api = make_ui("tuff.gb", rom, state={b"skip_mode": 2})
    gb = api[b"gb"]()
    # Get into gameplay (title -> A), then measure a clean window.
    rt.eval("TICKS")(200)
    x, y = ZONE["a"]
    rt.eval("PDOWN")(x, y)
    rt.eval("PUP")(x, y)
    rt.eval("TICKS")(200)
    f0, d0, e0 = api[b"frames"](), api[b"disp_frames"](), rt.globals()[b"ENCODES"]
    rt.eval("TICKS")(600)
    df = api[b"frames"]() - f0
    dd = api[b"disp_frames"]() - d0
    de = rt.globals()[b"ENCODES"] - e0
    check("cadence: enough frames measured", df >= 60, f"df={df}")
    check("cadence: skip 2 displays ~1/3 of frames",
          abs(dd * 3 - df) <= 3, f"emulated {df}, displayed {dd}")
    check("cadence: encodes <= displayed frames",
          0 < de <= dd, f"encodes {de}, displayed {dd}")
    # Status line shows emulated/displayed fps.
    rt.eval("CLEAR_TEXT")()
    rt.eval("on_draw")(None, rt.globals()[b"g"])
    check("cadence: status line shows emu/displayed fps",
          re.search(rb"\d+/\d+ fps", rt.eval("TEXTS")()) is not None,
          rt.eval("TEXTS")()[:200])


def test_auto_adapts():
    rom = open("tests/roms/2048.gb", "rb").read()
    # Slow: frozen clock -> one frame per tick -> ~10 emulated fps.
    # Auto must NOT max the skip (that was the 7/1 fps slideshow):
    # below 20 emulated fps the cap is skip 1, so displayed stays
    # around half the emulated rate.
    rt, api = make_ui("2048.gb", rom, freeze_clock=True)
    rt.eval("TICKS")(30)
    check("auto: slow emulation caps skip at 1 (no slideshow)",
          api[b"auto_skip"]() == 1 and api[b"eff_skip"]() == 1,
          f"auto_skip={api[b'auto_skip']()}")
    f0, d0 = api[b"frames"](), api[b"disp_frames"]()
    rt.eval("TICKS")(100)
    df, dd = api[b"frames"]() - f0, api[b"disp_frames"]() - d0
    check("auto: slow game displayed >= ~half emulated",
          api[b"auto_skip"]() == 1 and dd * 2 >= df - 2,
          f"emulated {df}, displayed {dd}, skip {api[b'auto_skip']()}")
    # Fast: millis() advances 1 ms per 10 calls, so the tick runs to
    # the 6-frame cap -> ~60 emulated fps. Auto must fall to 0.
    rt2, api2 = make_ui("2048.gb", rom)
    rt2.execute("""
      local n = 0
      ctx.clock.millis = function() n = n + 1 return n // 10 end
    """)
    rt2.eval("TICKS")(60)
    check("auto: fast emulation falls to skip 0",
          api2[b"auto_skip"]() == 0 and api2[b"eff_skip"]() == 0,
          f"auto_skip={api2[b'auto_skip']()} frames={api2[b'frames']()}")
    rt2.eval("TICKS")(30)
    check("auto: never below 0",
          api2[b"auto_skip"]() == 0, f"auto_skip={api2[b'auto_skip']()}")


def test_input_with_skip():
    """2048 through the real UI path with Auto skipping on (frozen
    clock, so Auto sits at its slow-game cap, skip 1): highlight is
    immediate, tap Start still leaves the title."""
    rom = open("tests/roms/2048.gb", "rb").read()
    rt, api = make_ui("2048.gb", rom, freeze_clock=True)
    gb = api[b"gb"]()
    rt.eval("TICKS")(90)                 # ~90 frames at 1 frame/tick
    title = rt.eval("FBHASH")(gb)
    rt.eval("TICKS")(30)
    check("skip ui: title static, Auto at slow-game cap",
          rt.eval("FBHASH")(gb) == title and api[b"eff_skip"]() == 1,
          f"eff_skip={api[b'eff_skip']()}")
    rt.globals()[b"RECTN"] = 0
    rt.eval("on_draw")(None, rt.globals()[b"CANVAS"])
    base_rects = rt.globals()[b"RECTN"]
    x, y = ZONE["start"]
    rt.eval("TAPNIL")(x, y)
    rt.globals()[b"RECTN"] = 0
    rt.eval("on_draw")(None, rt.globals()[b"CANVAS"])
    check("skip ui: Start highlight shows immediately",
          rt.globals()[b"RECTN"] > base_rects, "no highlight before next tick")
    rt.eval("TICKS")(90)
    check("skip ui: tap Start leaves title with skipping on",
          rt.eval("FBHASH")(gb) != title, "still on title after Start")


# ---------------------------------------------------------------- synthetic slow game

def test_synth_busywait():
    rom = synth_rom("ly", 500)
    base, base_f, base_c = run_with_skip(rom, 0, frames=240, record_all=True)
    for skip in (1, 3):
        hashes, fcount, cycles = run_with_skip(rom, skip, frames=240)
        check(f"synth ly-poll skip{skip}: pictures/cycles identical",
              all(base[k] == v for k, v in hashes.items())
              and fcount == base_f and cycles == base_c,
              f"{len(hashes)} displayed, f{fcount}/{base_f}")
    # Through the UI with a frozen clock (device slow regime): Auto
    # must keep skip <= 1 and displayed ~half of emulated.
    rt, api = make_ui("synth.gb", rom, freeze_clock=True)
    rt.eval("TICKS")(50)
    f0, d0 = api[b"frames"](), api[b"disp_frames"]()
    rt.eval("TICKS")(200)
    df, dd = api[b"frames"]() - f0, api[b"disp_frames"]() - d0
    check("synth ly-poll UI: Auto skip <= 1, displayed ~half emulated",
          api[b"auto_skip"]() <= 1 and df >= 100 and dd * 2 >= df - 2,
          f"emulated {df}, displayed {dd}, skip {api[b'auto_skip']()}")


def test_host_refresh_economy():
    """Invalidate only on new picture/status/highlight; full refresh
    every 30 displayed frames, not emulated."""
    rom = open("tests/roms/tuff.gb", "rb").read()
    rt, api = make_ui("tuff.gb", rom, state={b"skip_mode": 3}, freeze_clock=True)
    rt.eval("TICKS")(100)
    x, y = ZONE["a"]; rt.eval("PDOWN")(x, y); rt.eval("PUP")(x, y)
    rt.eval("TICKS")(100)
    inv0 = rt.globals()[b"INV"]; enc0 = rt.globals()[b"ENCODES"]
    rt.eval("TICKS")(300)
    inv = rt.globals()[b"INV"] - inv0
    enc = rt.globals()[b"ENCODES"] - enc0
    check("host: invalidates ~= encodes + 1/s status, not per tick",
          inv <= enc + 32 and inv < 150,
          f"invalidates {inv}, encodes {enc}, ticks 300")
    # Full refresh cadence: count fulls over a long run at skip 3.
    full0 = rt.globals()[b"INVFULL"]; d0 = api[b"disp_frames"]()
    rt.eval("TICKS")(600)
    fulls = rt.globals()[b"INVFULL"] - full0
    dd = api[b"disp_frames"]() - d0
    check("host: full refresh ~every 30 displayed frames",
          dd >= 60 and 1 <= fulls <= dd // 30 + 1,
          f"fulls {fulls}, displayed {dd}")


def main():
    test_apu_stub()
    test_equivalence()
    test_menu_and_persistence()
    test_cadence()
    test_auto_adapts()
    test_input_with_skip()
    test_synth_busywait()
    test_host_refresh_economy()
    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILURES: {FAILURES}")
        sys.exit(1)
    print("ALL FRAMESKIP TESTS PASSED")


if __name__ == "__main__":
    main()
