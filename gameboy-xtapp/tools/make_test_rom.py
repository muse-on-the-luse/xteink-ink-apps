#!/usr/bin/env python3
"""Build a tiny homebrew Game Boy test ROM (32 KB, no MBC) for the xtapp.

The ROM is PC-test-only (Nintendo logo area is zeroed; no boot-ROM check is
emulated) and contains no copyrighted code or data. It:
  * sets BGP=0xE4 and LCDC=0x91,
  * writes tile 1 (solid) and tile 2 (checker) to VRAM,
  * fills tilemap row 0 with tile 1 and row 1 with tile 2,
  * counts frames in WRAM 0xC000 (once per VBlank),
  * sets WRAM 0xC001 to 1 when the A button is pressed.
Usage: python3 make_test_rom.py [out.gb]
"""
import struct
import sys

BASE = 0x150


class Asm:
    def __init__(self):
        self.code = bytearray()
        self.labels = {}
        self.fixups = []

    def emit(self, *bs):
        self.code.extend(bs)

    def label(self, name):
        self.labels[name] = BASE + len(self.code)

    def _rel(self, name):
        self.fixups.append(("rel", len(self.code), name))
        self.code.append(0)

    def _abs(self, name):
        self.fixups.append(("abs", len(self.code), name))
        self.code.extend((0, 0))

    # -- one-byte / simple ops
    def nop(self): self.emit(0x00)
    def halt(self): self.emit(0x76)
    def inc_hl_mem(self): self.emit(0x34)
    def dec_b(self): self.emit(0x05)
    def ld_hl_a(self): self.emit(0x22)          # LD (HL+),A
    def xor_n(self, n): self.emit(0xEE, n)
    def and_n(self, n): self.emit(0xE6, n)
    def cp_n(self, n): self.emit(0xFE, n)
    def ld_a_n(self, n): self.emit(0x3E, n)
    def ld_b_n(self, n): self.emit(0x06, n)
    def ld_hl_nn(self, v): self.emit(0x21, v & 0xFF, (v >> 8) & 0xFF)
    def ldh_a_n(self, n): self.emit(0xF0, n)
    def ldh_n_a(self, n): self.emit(0xE0, n)
    def ld_nn_a(self, v): self.emit(0xEA, v & 0xFF, (v >> 8) & 0xFF)
    def jr_nz(self, name): self.emit(0x20); self._rel(name)
    def jr_z(self, name): self.emit(0x28); self._rel(name)
    def jp(self, name): self.emit(0xC3); self._abs(name)

    def resolve(self):
        for kind, pos, name in self.fixups:
            target = self.labels[name]
            if kind == "rel":
                # rel byte is at pos; next instruction is at BASE+pos+1
                rel = target - (BASE + pos + 1)
                assert -128 <= rel <= 127, (name, rel)
                self.code[pos] = rel & 0xFF
            else:
                self.code[pos] = target & 0xFF
                self.code[pos + 1] = (target >> 8) & 0xFF


def build():
    a = Asm()
    a.ld_a_n(0xE4); a.ldh_n_a(0x47)          # BGP = 11100100
    a.ld_a_n(0x91); a.ldh_n_a(0x40)          # LCDC on, BG on
    # tile 1 @ 0x8010: 16 x 0xFF (solid colour 3)
    a.ld_hl_nn(0x8010); a.ld_b_n(16); a.ld_a_n(0xFF)
    a.label("t1"); a.ld_hl_a(); a.dec_b(); a.jr_nz("t1")
    # tile 2 @ 0x8020: AA,55,AA,55... (checker colours 1/2)
    a.ld_hl_nn(0x8020); a.ld_b_n(8); a.ld_a_n(0xAA)
    a.label("t2"); a.ld_hl_a(); a.xor_n(0xFF); a.ld_hl_a(); a.xor_n(0xFF)
    a.dec_b(); a.jr_nz("t2")
    # tilemap row 0 (0x9800): tile 1 x32
    a.ld_hl_nn(0x9800); a.ld_b_n(32); a.ld_a_n(0x01)
    a.label("m1"); a.ld_hl_a(); a.dec_b(); a.jr_nz("m1")
    # tilemap row 1 (0x9820): tile 2 x32
    a.ld_hl_nn(0x9820); a.ld_b_n(32); a.ld_a_n(0x02)
    a.label("m2"); a.ld_hl_a(); a.dec_b(); a.jr_nz("m2")
    # counters
    a.ld_a_n(0); a.ld_nn_a(0xC000); a.ld_nn_a(0xC001)
    a.label("main")
    a.label("wait"); a.ldh_a_n(0x44); a.cp_n(144); a.jr_nz("wait")
    a.label("wait2"); a.ldh_a_n(0x44); a.cp_n(144); a.jr_z("wait2")
    a.ld_hl_nn(0xC000); a.inc_hl_mem()
    # joypad: select buttons, test A (bit 0). Real hardware: bit 5
    # (P15) low selects the action buttons, so write 0x10; bit 4 (P14)
    # low (0x20) selects the directions. This ROM originally wrote
    # 0x20 here -- the same swapped selection the core implemented --
    # which is why the joypad tests passed while real games, writing
    # the correct values, saw scrambled buttons.
    a.ld_a_n(0x10); a.ldh_n_a(0x00)  # 0x10: bit5 low selects buttons
    a.ldh_a_n(0x00); a.and_n(0x01); a.jr_nz("noa")
    a.ld_a_n(1); a.ld_nn_a(0xC001)
    a.label("noa")
    a.jp("main")
    a.resolve()

    rom = bytearray(0x8000)
    rom[0x100] = 0x00                    # NOP
    rom[0x101] = 0xC3                    # JP 0x0150
    rom[0x102] = 0x50
    rom[0x103] = 0x01
    title = b"GBTEST"
    rom[0x134:0x134 + len(title)] = title
    rom[0x147] = 0x00                    # no MBC
    rom[0x148] = 0x00                    # 32 KB
    rom[0x149] = 0x00                    # no RAM
    rom[0x150:0x150 + len(a.code)] = a.code
    # header checksum
    x = 0
    for i in range(0x134, 0x14D):
        x = (x - rom[i] - 1) & 0xFF
    rom[0x14D] = x
    # global checksum
    g = (sum(rom) - rom[0x14E] - rom[0x14F]) & 0xFFFF
    rom[0x14E] = (g >> 8) & 0xFF
    rom[0x14F] = g & 0xFF
    return bytes(rom)


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "test.gb"
    data = build()
    with open(out, "wb") as f:
        f.write(data)
    print(f"{out}: {len(data)} bytes, header checksum ok")
