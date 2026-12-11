#!/usr/bin/env python3
"""Profile opcode mix + memory-region mix per ROM (instrumented core copy).

Run: /tmp/luatest-venv/bin/python tests/profile_opcodes.py
"""
import os
import sys

sys.path.insert(0, "tools")
from lupa import lua55

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROMS_DIR = os.path.join(HERE, "tests", "roms")

RT = lua55.LuaRuntime(encoding=None)
RT.execute(open("/tmp/gbprof/gbcore_prof.lua", encoding="utf-8").read()
           .replace("return GB", "_G.GB = GB"))

ROMS = [("2048", "2048.gb"), ("Tobu Tobu Girl", "tobu.gb"),
        ("GB-Wordyl", "GBWORDYL_0.85_en.gb"), ("Tuff", "tuff.gb")]

INPUT_SCRIPT = [(120, "start", 10), (180, "a", 10),
                (300, "left", 12), (330, "right", 12), (360, "up", 12),
                (390, "down", 12), (420, "a", 10), (450, "b", 10)]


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


REGION = {0: "ROM0", 1: "ROM0", 2: "ROM0", 3: "ROM0", 4: "ROMx", 5: "ROMx",
          6: "ROMx", 7: "ROMx", 8: "VRAM", 9: "VRAM", 0xA: "ERAM", 0xB: "ERAM",
          0xC: "WRAM", 0xD: "WRAM", 0xE: "ECHO", 0xF: "OAM/IO/HRAM"}

for name, fn in ROMS:
    rom = open(os.path.join(ROMS_DIR, fn), "rb").read()
    gb = make_gb(rom)
    script = {}
    for f, btn, dur in INPUT_SCRIPT:
        script.setdefault(f, []).append((btn, dur))
    held = {}
    for frame in range(720):
        for btn, dur in script.get(frame, []):
            gb.set_button(btn.encode(), True)
            held[btn] = frame + dur
        for btn, rel in list(held.items()):
            if frame >= rel:
                gb.set_button(btn.encode(), False)
                del held[btn]
        gb.run_frame()
    ops = dict(gb._prof_op().items())
    total = sum(ops.values())
    top = sorted(ops.items(), key=lambda kv: -kv[1])[:15]
    print(f"\n== {name}: {total:,} instructions in 720 frames "
          f"({total / 720:,.0f}/frame, {total / 720 / 70224 * 4194304:,.0f} instr/s at full speed) ==")
    print("  top opcodes: " + ", ".join(f"0x{op:02X}:{c * 100 // total}%"
                                        for op, c in top))
    # Group by handler family
    fams = {"LD r,r'": 0, "ALU A,r": 0, "LD r,n": 0, "INC/DEC r": 0, "CB": 0,
            "JR": 0, "JP/CALL/RET": 0, "LDH": 0, "LD (HL)/A": 0, "PUSH/POP": 0,
            "16-bit": 0, "other": 0}
    for op, c in ops.items():
        if op == 0xCB:
            fams["CB"] += c
        elif 0x40 <= op <= 0x7F and op != 0x76:
            fams["LD r,r'"] += c
        elif 0x80 <= op <= 0xBF:
            fams["ALU A,r"] += c
        elif op in (0x06, 0x0E, 0x16, 0x1E, 0x26, 0x2E, 0x36, 0x3E):
            fams["LD r,n"] += c
        elif op in (0x04, 0x0C, 0x14, 0x1C, 0x24, 0x2C, 0x34, 0x3C,
                    0x05, 0x0D, 0x15, 0x1D, 0x25, 0x2D, 0x35, 0x3D):
            fams["INC/DEC r"] += c
        elif op in (0x18, 0x20, 0x28, 0x30, 0x38):
            fams["JR"] += c
        elif op in (0xC3, 0xC2, 0xCA, 0xD2, 0xDA, 0xCD, 0xC4, 0xCC, 0xD4,
                    0xDC, 0xC9, 0xC0, 0xC8, 0xD0, 0xD8, 0xD9, 0xE9) or 0xC7 <= op <= 0xFF and (op - 0xC7) % 8 == 0:
            fams["JP/CALL/RET"] += c
        elif op in (0xE0, 0xF0, 0xE2, 0xF2):
            fams["LDH"] += c
        elif op in (0x02, 0x12, 0x22, 0x32, 0x0A, 0x1A, 0x2A, 0x3A, 0xEA, 0xFA, 0x08):
            fams["LD (HL)/A"] += c
        elif op in (0xC5, 0xD5, 0xE5, 0xF5, 0xC1, 0xD1, 0xE1, 0xF1):
            fams["PUSH/POP"] += c
        elif op in (0x01, 0x11, 0x21, 0x31, 0x03, 0x13, 0x23, 0x33, 0x0B,
                    0x1B, 0x2B, 0x3B, 0x09, 0x19, 0x29, 0x39, 0xF8, 0xF9, 0xE8):
            fams["16-bit"] += c
        else:
            fams["other"] += c
    print("  families: " + ", ".join(f"{k} {v * 100 // total}%" for k, v in
                                     sorted(fams.items(), key=lambda kv: -kv[1]) if v))
    rd = dict(gb._prof_rd().items())
    rdt = sum(v for k, v in rd.items() if k < 0x100)
    wrt = sum(v for k, v in rd.items() if k >= 0x100)
    print(f"  rd calls: {rdt:,}  wr calls: {wrt:,}")
    agg = {}
    for k, v in rd.items():
        reg = REGION[(k & 0xFF) >> 4] if k < 0x100 else REGION[((k - 0x100) & 0xFF) >> 4]
        agg[("rd " if k < 0x100 else "wr ") + reg] = agg.get(("rd " if k < 0x100 else "wr ") + reg, 0) + v
    print("  mem mix: " + ", ".join(f"{k} {v * 100 // max(rdt + wrt, 1):.0f}%"
                                    for k, v in sorted(agg.items(), key=lambda kv: -kv[1])))
