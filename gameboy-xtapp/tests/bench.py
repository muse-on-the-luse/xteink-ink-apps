#!/usr/bin/env python3
"""PC benchmark for gbcore.lua + gbpng.lua, via lupa (Lua 5.5).

Measures, per open-source ROM, the emulated frames/sec and cycles/sec of
each stage separately (core, PPU render, PNG 8-bit, PNG 1-bit) and of the
full displayed-frame pipeline, plus CPU micro-benchmarks (tight JR loop,
NOP loop, WRAM load loop) that isolate dispatch vs memory cost.

Run: /tmp/luatest-venv/bin/python tests/bench.py
"""
import os
import sys
import time

sys.path.insert(0, "tools")
sys.path.insert(0, ".")
from lupa import lua55
from make_test_rom import Asm

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROMS_DIR = os.path.join(HERE, "tests", "roms")

RT = lua55.LuaRuntime(encoding=None)
RT.execute(open(os.path.join(HERE, "gameboy/src/gbcore.lua"), encoding="utf-8").read()
           .replace("return GB", "_G.GB = GB"))
RT.execute(open(os.path.join(HERE, "gameboy/src/gbpng.lua"), encoding="utf-8").read()
           .replace("return PNG", "_G.PNG = PNG"))

ROMS = [
    ("2048", "2048.gb"),
    ("Tobu Tobu Girl", "tobu.gb"),
    ("GB-Wordyl", "GBWORDYL_0.85_en.gb"),
    ("Tuff", "tuff.gb"),
]

INPUT_SCRIPT = [
    (120, "start", 10), (180, "a", 10),
    (300, "left", 12), (330, "right", 12), (360, "up", 12), (390, "down", 12),
    (420, "a", 10), (450, "b", 10),
]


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


def bench_rom(name, path, warmup=120, measure=600):
    rom = open(path, "rb").read()
    gb = make_gb(rom)
    script = {}
    for f, btn, dur in INPUT_SCRIPT:
        script.setdefault(f, []).append((btn, dur))
    held = {}
    # Warm-up: get past title screens into gameplay.
    for frame in range(warmup):
        for btn, dur in script.get(frame, []):
            gb.set_button(btn.encode(), True)
            held[btn] = frame + dur
        for btn, rel in list(held.items()):
            if frame >= rel:
                gb.set_button(btn.encode(), False)
                del held[btn]
        gb.run_frame()
        gb.render()
    # Measure: core (run_frame), render, PNG8, PNG1 separately.
    t_core = t_render = t_png8 = t_png1 = 0.0
    frames = 0
    for frame in range(measure):
        t0 = time.perf_counter()
        ready = gb.run_frame()
        t_core += time.perf_counter() - t0
        if ready:
            frames += 1
            t0 = time.perf_counter()
            gb.render()
            t_render += time.perf_counter() - t0
            t0 = time.perf_counter()
            RT.eval("PNG.encode")(gb.fb)
            t_png8 += time.perf_counter() - t0
            t0 = time.perf_counter()
            RT.eval("PNG.encode1bit")(gb.fb)
            t_png1 += time.perf_counter() - t0
    n = max(frames, 1)
    full_ms = (t_core + t_render + t_png8) / n * 1000
    return {
        "name": name,
        "frames": frames,
        "core_ms": t_core / n * 1000,
        "render_ms": t_render / n * 1000,
        "png8_ms": t_png8 / n * 1000,
        "png1_ms": t_png1 / n * 1000,
        "full_ms": full_ms,
        "fps_full": 1000.0 / full_ms if full_ms else 0,
        "cyc_per_s": 70224 / (t_core / n) if t_core else 0,
    }


def build_micro_rom(code_asm, title=b"MICRO"):
    """Assemble an Asm object into a full 32 KB ROM with a valid header."""
    code = bytes(code_asm.code)
    rom = bytearray(0x8000)
    rom[0x100] = 0x00
    rom[0x101:0x104] = bytes([0xC3, 0x50, 0x01])
    rom[0x134:0x134 + len(title)] = title
    rom[0x147] = 0x00
    rom[0x148] = 0x00
    rom[0x149] = 0x00
    rom[0x150:0x150 + len(code)] = code
    x = 0
    for i in range(0x134, 0x14D):
        x = (x - rom[i] - 1) & 0xFF
    rom[0x14D] = x
    return bytes(rom)


def micro_bench():
    """Isolate CPU dispatch vs memory cost with tiny hand-built ROMs."""
    out = {}

    # 1) Tight JR loop: 12 cycles per instruction, ROM fetch only.
    a = Asm()
    a.label("loop")
    a.emit(0x18)
    a._rel("loop")  # JR -2 (unconditional)
    rom = build_micro_rom(a)
    gb = make_gb(rom)
    t0 = time.perf_counter()
    gb.run_cycles(2000000)
    dt = time.perf_counter() - t0
    out["jr_loop_cyc_s"] = 2000000 / dt
    out["jr_loop_instr_s"] = (2000000 // 12) / dt

    # 2) NOP loop: 4 cycles per instruction, dispatch-dominated.
    a = Asm()
    a.label("loop")
    a.nop()
    a.emit(0x18)
    a._rel("loop")
    rom = build_micro_rom(a)
    gb = make_gb(rom)
    t0 = time.perf_counter()
    gb.run_cycles(2000000)
    dt = time.perf_counter() - t0
    # 2 instructions per 16 cycles (NOP 4 + JR 12)
    out["nop_loop_cyc_s"] = 2000000 / dt
    out["nop_loop_instr_s"] = (2000000 // 8) / dt

    # 3) WRAM load loop: LD A,(HL+) / DEC B / JR NZ — memory + ALU.
    a = Asm()
    a.ld_hl_nn(0xC000)
    a.ld_b_n(0)
    a.label("loop")
    a.emit(0x2A)  # LD A,(HL+)
    a.dec_b()
    a.jr_nz("loop")
    rom = build_micro_rom(a)
    gb = make_gb(rom)
    t0 = time.perf_counter()
    gb.run_cycles(2000000)
    dt = time.perf_counter() - t0
    out["wram_loop_cyc_s"] = 2000000 / dt

    # 4) Slice overhead: the host path — run_cycles(4000) per call.
    a = Asm()
    a.label("loop")
    a.emit(0x18)
    a._rel("loop")
    rom = build_micro_rom(a)
    gb = make_gb(rom)
    t0 = time.perf_counter()
    for _ in range(500):
        gb.run_cycles(4000)
    dt = time.perf_counter() - t0
    out["slice_4000_cyc_s"] = 2000000 / dt
    return out


def main():
    print("== per-ROM stage costs (PC, Lua 5.5 via lupa, 600 frames after warm-up) ==")
    print(f"{'ROM':<16} {'core':>7} {'render':>7} {'png8':>7} {'png1':>7} {'full':>7} {'fps':>6} {'cyc/s':>10}")
    results = []
    for name, fn in ROMS:
        r = bench_rom(name, os.path.join(ROMS_DIR, fn))
        results.append(r)
        print(f"{r['name']:<16} {r['core_ms']:7.2f} {r['render_ms']:7.2f} {r['png8_ms']:7.2f} "
              f"{r['png1_ms']:7.2f} {r['full_ms']:7.2f} {r['fps_full']:6.1f} {r['cyc_per_s']:10.0f}")
    avg_full = sum(r["full_ms"] for r in results) / len(results)
    avg_core = sum(r["core_ms"] for r in results) / len(results)
    print(f"{'AVERAGE':<16} {avg_core:7.2f} "
          f"{sum(r['render_ms'] for r in results)/len(results):7.2f} "
          f"{sum(r['png8_ms'] for r in results)/len(results):7.2f} "
          f"{sum(r['png1_ms'] for r in results)/len(results):7.2f} "
          f"{avg_full:7.2f} {1000/avg_full:6.1f}")
    print("\n(full = core + render + png8 per displayed frame; "
          "full-speed GB needs 70224 cycles/frame at 59.7 fps)")
    print("\n== CPU micro-benchmarks (cycles/sec on this PC) ==")
    m = micro_bench()
    for k, v in m.items():
        print(f"  {k:<22} {v:>14,.0f}")
    print(f"  {'full-speed need':<22} {4194304:>14,}")


if __name__ == "__main__":
    main()
