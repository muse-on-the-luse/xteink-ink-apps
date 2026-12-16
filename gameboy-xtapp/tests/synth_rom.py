#!/usr/bin/env python3
"""Synthetic Super Mario Land-shaped test ROMs (no copyrighted code/data).

We do not have (and must not download) a Super Mario Land ROM, so the
pathology Landa reported on device (7/1 emulated/displayed fps, Auto
at skip 3, 16 Dec 2026) is reproduced with homebrew-shaped scenes:
40 8x16 sprites, window status bar, scrolling, per-frame VRAM
streaming + sprite updates + APU register writes, synchronised either
by HALT/VBlank interrupt (modern style) or by busy-waiting on LY/STAT
(early-1990s style, no HALT fast-forward benefit).
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
from make_test_rom import Asm


def _fill(a, addr, count, step=1):
    a.ld_hl_nn(addr)
    a.emit(0x01, count & 0xFF, count >> 8)
    a.emit(0x16, 0)
    a.label(f"fill{addr:x}")
    a.emit(0x7A, 0x22)
    for _ in range(step):
        a.emit(0x14)                       # INC D
    a.emit(0x0B, 0x78, 0xB1)               # DEC BC; LD A,B; OR C
    a.jr_nz(f"fill{addr:x}")


def _setup(a):
    a.ld_a_n(0xE4); a.ldh_n_a(0x47); a.ldh_n_a(0x48); a.ldh_n_a(0x49)
    _fill(a, 0x8000, 0x800, 1)             # tile data, varied
    _fill(a, 0x9800, 0x400, 7)             # BG tilemap
    _fill(a, 0x9C00, 0x400, 3)             # window tilemap
    _fill(a, 0xC000, 0x400, 5)             # WRAM source pattern
    a.ld_hl_nn(0xFE00)                     # 40 sprites, spread out
    for i in range(40):
        for v in (16 + (i * 13) % 128, 8 + (i * 29) % 152,
                  (i * 2) & 0xFE, (i % 4) << 4):
            a.ld_a_n(v); a.ld_hl_a()
    a.ld_a_n(7);   a.ldh_n_a(0x4B)         # WX
    a.ld_a_n(112); a.ldh_n_a(0x4A)         # WY (status bar)
    a.ld_a_n(0xF7); a.ldh_n_a(0x40)        # LCDC on, win 9C00+on, 8000, 8x16 spr, BG


def _work(a, burn, tag):
    a.ldh_a_n(0x43); a.emit(0x3C); a.ldh_n_a(0x43)   # SCX++
    a.ldh_a_n(0x42); a.emit(0x3C); a.ldh_n_a(0x42)   # SCY++
    a.ld_hl_nn(0xC000); a.emit(0x11, 0x00, 0x98); a.ld_b_n(0)
    a.label("copy" + tag)
    a.emit(0x2A, 0x12, 0x13, 0x05)         # stream 256B WRAM -> tilemap
    a.jr_nz("copy" + tag)
    a.ld_hl_nn(0xFE01); a.emit(0x06, 40)
    a.label("spr" + tag)
    a.emit(0x7E, 0x3C, 0x77, 0x23, 0x23, 0x23, 0x23, 0x05)
    a.jr_nz("spr" + tag)                   # move all 40 sprites
    for r in range(0x10, 0x27):            # music-engine APU writes
        a.ld_a_n(0xFF); a.ldh_n_a(r)
    a.ld_a_n(0x20); a.ldh_n_a(0x00); a.ldh_a_n(0x00)  # joypad both groups
    a.ld_a_n(0x10); a.ldh_n_a(0x00); a.ldh_a_n(0x00)
    if burn:
        a.emit(0x01, burn & 0xFF, burn >> 8)
        a.label("burn" + tag)
        a.emit(0x0B, 0x78, 0xB1)
        a.jr_nz("burn" + tag)
    a.ld_hl_nn(0xC100); a.inc_hl_mem()     # frame counter


def synth_rom(sync="ly", burn=500):
    """sync: 'halt' | 'ly' | 'stat'. burn: ALU loop iterations/frame."""
    a = Asm()
    _setup(a)
    if sync == "halt":
        a.ld_a_n(1); a.ld_nn_a(0xFFFF); a.emit(0xFB)   # IE=1, EI
        a.label("main"); a.halt(); _work(a, burn, "h"); a.jp("main")
    elif sync == "ly":
        a.label("main")
        a.label("w1"); a.ldh_a_n(0x44); a.cp_n(144); a.jr_nz("w1")
        a.label("w2"); a.ldh_a_n(0x44); a.cp_n(144); a.jr_z("w2")
        _work(a, burn, "l"); a.jp("main")
    elif sync == "stat":
        a.label("main")
        a.label("w1"); a.ldh_a_n(0x41); a.and_n(3); a.cp_n(1); a.jr_nz("w1")
        a.label("w2"); a.ldh_a_n(0x41); a.and_n(3); a.cp_n(1); a.jr_z("w2")
        _work(a, burn, "s"); a.jp("main")
    else:
        raise ValueError(sync)
    a.resolve()
    rom = bytearray(0x8000)
    rom[0x40] = 0xD9                       # VBlank ISR: RETI
    rom[0x100] = 0x00
    rom[0x101:0x104] = bytes([0xC3, 0x50, 0x01])
    rom[0x134:0x13A] = b"SYNTHL"
    rom[0x150:0x150 + len(a.code)] = a.code
    x = 0
    for i in range(0x134, 0x14D):
        x = (x - rom[i] - 1) & 0xFF
    rom[0x14D] = x
    return bytes(rom)
