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
sys.path.insert(0, "tests")
from lupa import lua55
from make_test_rom import Asm
from synth_rom import synth_rom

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
    rom = path if isinstance(path, bytes) else open(path, "rb").read()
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

    # 5) APU register writes: LD A,0xFF / LD (0xFF26),A / JR loop.
    # The core does no APU simulation (writes ignored, reads $FF), so
    # this should cost the same as any other IO write — there is no
    # per-cycle audio work to skip. Compare with the WRAM loop above.
    a = Asm()
    a.label("loop")
    a.emit(0x3E, 0xFF)        # LD A,0xFF
    a.emit(0xEA, 0x26, 0xFF)  # LD (0xFF26),A  (NR52)
    a.emit(0x18)
    a._rel("loop")
    rom = build_micro_rom(a)
    gb = make_gb(rom)
    t0 = time.perf_counter()
    gb.run_cycles(2000000)
    dt = time.perf_counter() - t0
    out["apu_write_cyc_s"] = 2000000 / dt
    return out


def bench_skip(name, path, warmup=120, measure=600, device_factor=20):
    """Emulated fps at each fixed frame-skip level, plus Auto simulated
    at device speed. Displayed frames pay render + 1-bit PNG (the app
    default); skipped frames pay core only. Auto on PC would fall
    straight to skip 0 (PC is far faster than real-time), so the
    controller is simulated with virtual time = wall time x
    device_factor (PC full pipeline ~6.1 ms/frame vs ~5-10 displayed
    fps reported on the reader => factor roughly 16-33; 20 is the
    middle). The controller logic mirrors main.lua (retuned 16 Dec
    2026 after Super Mario Land read 7/1 fps at skip 3 on device):
    start skip 1, cap by emulated-rate band (<=1 below 20 fps, <=2
    below 35), displayed floor ~5 fps. auto_old_* keeps the previous
    controller (start 2, chase 45..58, cap 3) for comparison."""
    rom = path if isinstance(path, bytes) else open(path, "rb").read()
    script = {}
    for f, btn, dur in INPUT_SCRIPT:
        script.setdefault(f, []).append((btn, dur))

    def warmed_gb():
        gb = make_gb(rom)
        held = {}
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
        return gb

    out = {"name": name}
    for skip in (0, 1, 2, 3):
        gb = warmed_gb()
        since = 0
        disp = 0
        t0 = time.perf_counter()
        for _ in range(measure):
            gb.run_frame()
            if since >= skip:
                since = 0
                disp += 1
                if gb.render():
                    RT.eval("PNG.encode1bit")(gb.fb)
            else:
                since += 1
        dt = time.perf_counter() - t0
        out[f"skip{skip}_fps"] = measure / dt
        out[f"skip{skip}_disp"] = disp / dt

    # Auto simulation at device speed (new + old controller).
    for prefix, start_skip in (("auto", 1), ("auto_old", 2)):
        gb = warmed_gb()
        skip = start_skip
        since = 0
        disp = 0
        frames = 0
        win_frames = 0
        win_disp = 0
        win_t = 0.0
        total_t = 0.0
        target = 1200
        while frames < target:
            t0 = time.perf_counter()
            gb.run_frame()
            if since >= skip:
                since = 0
                disp += 1
                win_disp += 1
                if gb.render():
                    RT.eval("PNG.encode1bit")(gb.fb)
            else:
                since += 1
            dt = (time.perf_counter() - t0) * device_factor
            total_t += dt
            win_t += dt
            frames += 1
            win_frames += 1
            if win_t >= 1.0:  # one simulated second: adjust like main.lua
                fps = win_frames / win_t
                fpsd = win_disp / win_t
                if prefix == "auto_old":
                    if fps < 45 and skip < 3:
                        skip += 1
                    elif fps > 58 and skip > 0:
                        skip -= 1
                else:
                    cap = 1 if fps < 20 else (2 if fps < 35 else 3)
                    if skip > cap:
                        skip = cap
                    elif fps < 45 and skip < cap and fpsd * (skip + 1) >= 5 * (skip + 2):
                        skip += 1
                    elif fps > 58 and skip > 0:
                        skip -= 1
                win_frames = 0
                win_disp = 0
                win_t = 0.0
        out[prefix + "_skip"] = skip
        out[prefix + "_fps"] = frames / total_t
        out[prefix + "_disp"] = disp / total_t
    return out



def simulate_device(core_ms, render_ms, png_ms, factor=14, draw_ms=30,
                    full_ms=600, seconds=60, mode="auto", frozen=False,
                    host_fixes=True):
    """Tick-accurate device-regime simulation of main.lua's loop.

    Costs are PC ms x factor. Tick every 100 ms, overruns coalesce.
    run_budgeted: 4000-cycle slices, 70 ms wall budget (encode after
    the loop, outside the budget), frozen-clock budget one frame.
    draw_ms = host invalidate/redraw cost, full_ms = full e-ink
    refresh extra. mode: 'auto' (current), 'auto_old' (pre-16-Dec),
    'skip0'..'skip3'. host_fixes=False reproduces the old host path
    (invalidate every tick, full refresh every 30 emulated frames,
    render per displayed frame); True is the current build
    (invalidate on new picture/status, full every 30 displayed,
    render once per tick). Auto adjusts per 10 ticks from
    tick-counted fps, exactly as main.lua does -- note the status
    line therefore reads frames-per-10-ticks, not per real second
    when ticks overrun."""
    C, R, P = core_ms * factor, render_ms * factor, png_ms * factor
    t = sched = 0.0
    ticks = emu = disp = since = 0
    skip = 1 if mode == "auto" else (2 if mode == "auto_old" else int(mode[-1]))
    fps_c = fps_d = fulls = since_full = 0
    frame_left = C
    while sched < seconds * 1000:
        start = max(sched, t)
        t = start
        ticks += 1
        ran = nframes = ndisp = 0
        rendered = want_render = False
        while ran < 421344:
            slice_ms = C * 4000 / 70224
            t += slice_ms
            ran += 4000
            frame_left -= slice_ms
            if frame_left <= 0:
                frame_left += C
                nframes += 1
                if since >= skip:
                    since = 0
                    ndisp += 1
                    if host_fixes:
                        want_render = True
                    else:
                        t += R
                        rendered = True
                else:
                    since += 1
            if frozen:
                if ran >= 70224:
                    break
            elif t - start >= 70:
                break
        if want_render:
            t += R
            rendered = True
        emu += nframes
        disp += ndisp
        fps_c += nframes
        fps_d += ndisp
        since_full += ndisp
        if rendered:
            t += P
        if host_fixes:
            if rendered or ticks % 10 == 0:
                t += draw_ms
            if rendered and since_full >= 30:
                since_full = 0
                t += full_ms
                fulls += 1
        else:
            if nframes > 0:
                t += draw_ms
                if emu % 30 < nframes and emu >= 30:
                    t += full_ms
                    fulls += 1
        if ticks % 10 == 0:
            fps, fpsd = fps_c, fps_d
            fps_c = fps_d = 0
            if mode == "auto_old":
                if fps < 45 and skip < 3:
                    skip += 1
                elif fps > 58 and skip > 0:
                    skip -= 1
            elif mode == "auto":
                cap = 1 if fps < 20 else (2 if fps < 35 else 3)
                if skip > cap:
                    skip = cap
                elif fps < 45 and skip < cap and fpsd * (skip + 1) >= 5 * (skip + 2):
                    skip += 1
                elif fps > 58 and skip > 0:
                    skip -= 1
        sched += 100
        if sched < t:
            sched = t
    return {"emu": emu / seconds, "disp": disp / seconds,
            "ticks": ticks / seconds, "skip": skip, "fulls": fulls}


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
    print("\n== frame skipping: emulated fps (displayed fps) per skip level ==")
    print("   displayed frames pay render + 1-bit PNG; skipped frames core only.")
    print("   Auto is simulated at 20x PC cost (device estimate, see bench_skip).")
    print(f"{'ROM':<16} {'skip0':>13} {'skip1':>13} {'skip2':>13} {'skip3':>13} {'auto':>16}")
    skip_results = []
    for name, fn in ROMS:
        r = bench_skip(name, os.path.join(ROMS_DIR, fn))
        skip_results.append(r)
        cells = " ".join(f"{r[f'skip{s}_fps']:6.0f} ({r[f'skip{s}_disp']:4.0f})"
                         for s in (0, 1, 2, 3))
        print(f"{r['name']:<16} {cells} "
              f"{r['auto_fps']:6.1f} ({r['auto_disp']:4.1f}) s{r['auto_skip']}")
    for s in (0, 1, 2, 3):
        avg = sum(r[f"skip{s}_fps"] for r in skip_results) / len(skip_results)
        print(f"  average skip{s}: {avg:.0f} emulated fps on PC"
              f"  (~{avg/20:.1f} at 20x device cost)")
    print("\n== synthetic SML-shaped ROMs (40 sprites, window, scroll, streaming) ==")
    synth = {}
    for label, rom in [("synth HALT", synth_rom("halt", 500)),
                       ("synth LY-poll", synth_rom("ly", 500)),
                       ("synth STAT-poll", synth_rom("stat", 500))]:
        r = bench_rom(label, rom, warmup=60, measure=300)
        synth[label] = r
        print(f"{r['name']:<16} {r['core_ms']:7.2f} {r['render_ms']:7.2f} {r['png8_ms']:7.2f} "
              f"{r['png1_ms']:7.2f} {r['full_ms']:7.2f} {r['fps_full']:6.1f} {r['cyc_per_s']:10.0f}")
        sk = bench_skip(label, rom, warmup=60, measure=300)
        print(f"  skip0 {sk['skip0_fps']:.0f} ({sk['skip0_disp']:.0f})  "
              f"skip1 {sk['skip1_fps']:.0f} ({sk['skip1_disp']:.0f})  "
              f"skip3 {sk['skip3_fps']:.0f} ({sk['skip3_disp']:.0f})  "
              f"auto@20x {sk['auto_fps']:.1f} ({sk['auto_disp']:.1f}) s{sk['auto_skip']}  "
              f"auto_old@20x {sk['auto_old_fps']:.1f} ({sk['auto_old_disp']:.1f}) s{sk['auto_old_skip']}")
    print("\n== device-regime simulation (factor 14, draw 30ms, full 600ms) ==")
    print("   emu/disp are per real second; the status line reads per 10 ticks.")
    for label in ("synth LY-poll", "synth HALT"):
        r = synth[label]
        for frozen in (False, True):
            for mode, fixes in [("auto_old", False), ("auto", True),
                                ("skip0", True), ("skip1", True)]:
                d = simulate_device(r["core_ms"], r["render_ms"], r["png1_ms"],
                                    mode=mode, frozen=frozen, host_fixes=fixes)
                print(f"  {label:<14} frozen={frozen!s:<5} {mode:<8} fixes={fixes!s:<5} "
                      f"emu {d['emu']:5.1f} disp {d['disp']:5.1f} ticks/s {d['ticks']:4.1f} "
                      f"skip {d['skip']} fulls {d['fulls']}")
    print("\n== CPU micro-benchmarks (cycles/sec on this PC) ==")
    m = micro_bench()
    for k, v in m.items():
        print(f"  {k:<22} {v:>14,.0f}")
    print(f"  {'full-speed need':<22} {4194304:>14,}")


if __name__ == "__main__":
    main()
