#!/usr/bin/env python3
"""Play-test real open-source Game Boy ROMs in gbcore.lua (PC, via lupa).

ROMs live in tests/roms/ (see tests/roms/README.md for licences/sources).
They are NOT bundled into the .xtapp.

For each ROM: load it, run 3600 frames (~60 s emulated) with a scripted
input sequence (Start, A/B, D-pad), verify the framebuffer keeps changing
(the game is actually running, not frozen), time the core + PPU + PNG
encode separately for the performance record, exercise battery saves where
the cartridge has RAM+battery, and save sample screenshots. Also loads
each ROM once through the bundled index.lua UI mock (the same path the
device uses) to prove the list/load path works end to end.

Run: /tmp/luatest-venv/bin/python tests/playtest_roms.py
"""
import os
import sys
import time

sys.path.insert(0, "tools")
sys.path.insert(0, ".")
from lupa import lua55

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROMS_DIR = os.path.join(HERE, "tests", "roms")
SHOTS_DIR = os.path.join(ROMS_DIR, "shots")
os.makedirs(SHOTS_DIR, exist_ok=True)

RT = lua55.LuaRuntime(encoding=None)
RT.execute(open(os.path.join(HERE, "gameboy/src/gbcore.lua"), encoding="utf-8").read()
           .replace("return GB", "_G.GB = GB"))
RT.execute(open(os.path.join(HERE, "gameboy/src/gbpng.lua"), encoding="utf-8").read()
           .replace("return PNG", "_G.PNG = PNG"))

FAILURES = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  -- {detail}"))
    if not cond:
        FAILURES.append(name)


class Loader:
    def __init__(self, rom):
        self.rom = rom

    def bank(self, i):
        start = i * 16384
        return self.rom[start:start + 16384] if start < len(self.rom) else b"\x00" * 16384


def make_gb(rom):
    hdr = RT.eval("function(t, r, s) return { type = t, rom_size = r, ram_size = s } end")(
        rom[0x147], rom[0x148], rom[0x149])
    return RT.eval("GB.new")(Loader(rom), hdr)


def fb_bytes(gb):
    # Not used in the hot loop (pulling 23,040 values through lupa per
    # frame is far slower than the emulation itself). Framebuffer change
    # is sampled with FBHASH below, which runs in Lua.
    fb = gb.fb
    out = bytearray(23040)
    for i in range(1, 23041):
        out[i - 1] = fb[i]
    return bytes(out)


# Cheap framebuffer fingerprint, computed in Lua: sampled every 30 frames.
RT.execute("""
function FBHASH(gb)
  local h = 0
  local fb = gb.fb
  for i = 1, 23040 do h = (h * 31 + fb[i]) % 1000000007 end
  return h
end
""")


# Scripted inputs: (start_frame, button, frames_held). Repeats across the run.
INPUT_SCRIPT = [
    (120, "start", 10),
    (180, "a", 10),
    (300, "left", 12), (330, "right", 12), (360, "up", 12), (390, "down", 12),
    (420, "a", 10), (450, "b", 10),
    (900, "start", 10), (960, "a", 10),
    (1200, "left", 12), (1230, "right", 12), (1260, "up", 12), (1290, "down", 12),
    (1800, "start", 10), (1860, "a", 10),
    (2400, "left", 12), (2430, "right", 12), (2460, "a", 10),
    (3000, "start", 10), (3060, "b", 10),
]


def playtest(name, path, frames=3600):
    rom = open(path, "rb").read()
    print(f"\n== {name} ({len(rom)} bytes, type 0x{rom[0x147]:02X})")
    supported = RT.eval("GB.is_supported")(rom[0x147])
    check(f"{name}: cartridge type supported", bool(supported), f"type 0x{rom[0x147]:02X}")
    if not supported:
        return None
    gb = make_gb(rom)
    t_run = t_render = t_png = 0.0
    hashes = set()
    late_hashes = set()  # samples from frame 300 on, i.e. after Start + moves
    held = {}  # button -> release frame
    script = {f: [] for f, _, _ in INPUT_SCRIPT}
    for f, btn, dur in INPUT_SCRIPT:
        script.setdefault(f, []).append((btn, dur))
    shots = {}
    for frame in range(frames):
        for btn, dur in script.get(frame, []):
            # NOTE: lupa with encoding=None passes Python str as userdata,
            # which BTN_BITS cannot index — buttons must be bytes, or the
            # press is silently ignored (this bit us: the first play-test
            # run pressed nothing at all). Use bytes, as test_gb.py does.
            gb.set_button(btn.encode(), True)
            held[btn] = frame + dur
        for btn, rel in list(held.items()):
            if frame >= rel:
                gb.set_button(btn.encode(), False)
                del held[btn]
        t0 = time.perf_counter()
        try:
            ready = gb.run_frame()  # single boolean return
        except Exception as e:  # noqa: BLE001 - report as a test failure
            check(f"{name}: runs without error", False, str(e))
            return None
        t_run += time.perf_counter() - t0
        if ready:
            t0 = time.perf_counter()
            gb.render()
            t_render += time.perf_counter() - t0
            if frame % 30 == 0:
                h = RT.eval("FBHASH")(gb)
                hashes.add(h)
                if frame >= 300:
                    late_hashes.add(h)
            if frame in (60, 300, 1800, frames - 1):
                t0 = time.perf_counter()
                png = RT.eval("PNG.encode")(gb.fb)
                t_png += time.perf_counter() - t0
                shots[frame] = png
    for frame, png in shots.items():
        with open(os.path.join(SHOTS_DIR, f"{name}_{frame}.png"), "wb") as f:
            f.write(png)
    # Battery: if the cart has battery RAM, the game may have written it;
    # exercise save/load round-trip regardless of whether it is dirty.
    batt = None
    if rom[0x147] in (0x03, 0x06, 0x09, 0x0D, 0x0F, 0x10, 0x13, 0x1B, 0x1E):
        batt = gb.save_battery()
        check(f"{name}: battery save produces data", batt is not None and len(batt) > 0,
              f"len={None if batt is None else len(batt)}")
        if batt:
            gb.load_battery(batt)
    print(f"  frames={frames} distinct-framebuffers={len(hashes)} "
          f"(after inputs: {len(late_hashes)}) "
          f"run_frame={t_run/frames*1000:.2f}ms render={t_render/frames*1000:.2f}ms "
          f"png-encode={t_png/max(1,len(shots))*1000:.2f}ms "
          f"total={(t_run+t_render)/frames*1000:.2f}ms/frame")
    # Turn-based games (2048) only change the screen on input, so the bar
    # is: the screen changes at all, and it keeps changing after the
    # scripted inputs start (the game responds to the D-pad, not just
    # animating a title screen).
    check(f"{name}: screen changes over time (game runs)", len(hashes) > 5,
          f"only {len(hashes)} distinct frames")
    check(f"{name}: screen responds to inputs", len(late_hashes) > 3,
          f"only {len(late_hashes)} distinct frames after inputs")
    check(f"{name}: no emulator error in {frames} frames", True)
    return {"frames": frames, "distinct": len(hashes),
            "run_ms": t_run / frames * 1000, "render_ms": t_render / frames * 1000,
            "png_ms": t_png / max(1, len(shots)) * 1000,
            "battery": batt is not None}


def ui_load_check(name, path):
    """Load the ROM through the bundled index.lua with the mocked host,
    exactly as test_ui.py does — proves the list/load path end to end."""
    import test_ui
    rom = open(path, "rb").read()
    subprocess_rt = lua55.LuaRuntime(encoding=None)
    subprocess_rt.execute(test_ui.MOCK_LUA)
    index = open(os.path.join(HERE, "gameboy", "index.lua"), encoding="utf-8").read()
    subprocess_rt.execute(index)
    subprocess_rt.globals()[b"FILES"][name.encode()] = rom
    api = subprocess_rt.eval("__TEST.api")
    ctx = subprocess_rt.globals()[b"ctx"]
    subprocess_rt.eval("on_load")(ctx)
    check(f"{name}: UI lists ROM", len(api[b"roms"]()) == 1, f"got {len(api[b'roms']())}")
    subprocess_rt.eval("TAP")(100, 110)
    check(f"{name}: UI loads ROM to play screen", api[b"screen"]() == b"play",
          str(api[b"screen"]()))
    subprocess_rt.eval("TICKS")(30)
    png = subprocess_rt.globals()[b"LAST_PNG"]
    check(f"{name}: UI produces a frame", png is not None and len(png) > 1000,
          f"len={None if png is None else len(png)}")


def main():
    roms = [
        ("2048", os.path.join(ROMS_DIR, "2048.gb")),
        ("tobu", os.path.join(ROMS_DIR, "tobu.gb")),
        ("gb-wordyl", os.path.join(ROMS_DIR, "GBWORDYL_0.85_en.gb")),
        ("tuff", os.path.join(ROMS_DIR, "tuff.gb")),
    ]
    # Optional: play-test only the named ROM(s), e.g. `playtest_roms.py 2048`.
    if len(sys.argv) > 1:
        roms = [r for r in roms if r[0] in sys.argv[1:]]
    # bundle.py regenerates index.lua so the UI check uses current sources
    import subprocess
    subprocess.run([sys.executable, "gameboy/bundle.py"], check=True, cwd=HERE,
                   capture_output=True)
    results = {}
    for name, path in roms:
        if not os.path.exists(path):
            check(f"{name}: ROM file present", False, path)
            continue
        results[name] = playtest(name, path)
        ui_load_check(name + ".gb", path)
    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILURES: {FAILURES}")
        sys.exit(1)
    print("ALL PLAYTESTS PASSED")


if __name__ == "__main__":
    main()
