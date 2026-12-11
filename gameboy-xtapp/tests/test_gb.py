#!/usr/bin/env python3
"""PC test harness for gbcore.lua + gbpng.lua, driven through lupa (Lua 5.5).

Builds small homebrew ROMs with the assembler in tools/make_test_rom.py and
checks CPU flags, memory, PPU rendering, joypad, and save/load round-trips.
Run: /tmp/luatest-venv/bin/python tests/test_gb.py
"""
import sys, time
sys.path.insert(0, "tools")
sys.path.insert(0, ".")
from lupa import lua55
from make_test_rom import Asm, build as build_test_rom

RT = lua55.LuaRuntime(encoding=None)
CORE_SRC = open("gameboy/src/gbcore.lua", encoding="utf-8").read()
PNG_SRC = open("gameboy/src/gbpng.lua", encoding="utf-8").read()
RT.execute(CORE_SRC.replace("return GB", "_G.GB = GB"))
RT.execute(PNG_SRC.replace("return PNG", "_G.PNG = PNG"))

FAILURES = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  -- {detail}"))
    if not cond:
        FAILURES.append(name)


class Loader:
    def __init__(self, rom):
        self.banks = {}
        self.rom = rom

    def bank(self, i):
        if i not in self.banks:
            start = i * 16384
            self.banks[i] = self.rom[start:start + 16384] if start < len(self.rom) else b"\x00" * 16384
        return self.banks[i]


def make_gb(rom, hdr_extra=None):
    # Build the header as a real Lua table (Python dict keys arrive as bytes
    # under encoding=None and Lua's h.type lookup then misses).
    hdr = RT.eval("function(t, r, s) return { type = t, rom_size = r, ram_size = s } end")(
        rom[0x147], rom[0x148], rom[0x149])
    loader = Loader(rom)
    gb = RT.eval("GB.new")(loader, hdr)
    return gb


def build_rom(code_asm, cart_type=0x00, rom_size=0x00, ram_size=0x00, title=b"TEST"):
    """Assemble an Asm object into a full 32 KB ROM with a valid header."""
    code = bytes(code_asm.code)
    rom = bytearray(0x8000)
    rom[0x100] = 0x00
    rom[0x101:0x104] = bytes([0xC3, 0x50, 0x01])
    rom[0x134:0x134 + len(title)] = title
    rom[0x147] = cart_type
    rom[0x148] = rom_size
    rom[0x149] = ram_size
    rom[0x150:0x150 + len(code)] = code
    x = 0
    for i in range(0x134, 0x14D):
        x = (x - rom[i] - 1) & 0xFF
    rom[0x14D] = x
    return bytes(rom)


def run_until_halt(gb, max_cycles=20000):
    gb.run_cycles(max_cycles)


def wram(gb, addr):
    return gb.read(addr)


# ---------------- CPU unit tests (each snippet stores results in WRAM) --------
def snippet_test(name, build_fn, expects):
    a = Asm()
    build_fn(a)
    a.halt()
    a.resolve()
    rom = build_rom(a)
    gb = make_gb(rom)
    run_until_halt(gb)
    ok = True
    detail = []
    for addr, want in expects.items():
        got = wram(gb, addr)
        if got != want:
            ok = False
            detail.append(f"@{addr:#x} got {got:#x} want {want:#x}")
    check(name, ok, "; ".join(detail))


def store_af(a, addr):
    a.emit(0xF5)          # PUSH AF
    a.emit(0xE1)          # POP HL
    a.emit(0x7D)          # LD A,L
    a.ld_nn_a(addr)


def t_add_flags(a):
    a.ld_a_n(0x3C); a.emit(0xC6, 0xC6)   # ADD A,0xC6 -> 0x02, F=0x30
    a.ld_nn_a(0xC000)
    store_af(a, 0xC001)


def t_daa(a):
    a.ld_a_n(0x15); a.emit(0xC6, 0x27)   # ADD -> 0x3C
    a.emit(0x27)                          # DAA -> 0x42
    a.ld_nn_a(0xC000)


def t_cb(a):
    a.ld_a_n(0x00); a.emit(0xCB, 0xDF)   # SET 3,A -> 0x08
    a.ld_nn_a(0xC000)
    a.emit(0xCB, 0x47)                    # BIT 0,A -> Z=1
    store_af(a, 0xC001)                   # F should be 0xA0 (Z+H)
    a.ld_a_n(0x3C); a.emit(0xCB, 0x37)   # SWAP A -> 0xC3
    a.ld_nn_a(0xC002)


def t_sub_sbc(a):
    a.ld_a_n(0x10); a.emit(0xD6, 0x20)   # SUB 0x20 -> 0xF0, F=0x50
    a.ld_nn_a(0xC000)
    store_af(a, 0xC001)
    a.ld_a_n(0x00); a.emit(0x37)          # SCF
    a.emit(0xDE, 0x00)                    # SBC A,0 -> 0xFF, F=0x70
    a.ld_nn_a(0xC002)
    store_af(a, 0xC003)


def t_16bit(a):
    a.ld_hl_nn(0x1234); a.emit(0x29)      # ADD HL,HL -> 0x2468
    a.emit(0x7C); a.ld_nn_a(0xC000)       # LD A,H
    a.emit(0x7D); a.ld_nn_a(0xC001)       # LD A,L


def t_call_stack(a):
    a.emit(0xCD, 0x00, 0x00)              # placeholder, patched below
    # (patched after resolve by hand: call target = label "sub")
    a.ld_nn_a(0xC000)
    a.emit(0x31, 0x00, 0xD0)              # LD SP,0xD000
    a.ld_hl_nn(0xBEEF); a.emit(0xE5)      # PUSH HL
    a.emit(0xC1)                          # POP BC
    a.emit(0x78); a.ld_nn_a(0xC001)       # LD A,B -> 0xBE
    a.emit(0x79); a.ld_nn_a(0xC002)       # LD A,C -> 0xEF
    a.halt()
    a.label("sub")
    a.ld_a_n(0x5A); a.emit(0xC9)          # RET
    # fix the CALL address (bytes at 0x150+1..2)
    tgt = a.labels["sub"]
    a.code[1] = tgt & 0xFF
    a.code[2] = (tgt >> 8) & 0xFF
    a.resolve()


def t_loop_ldh(a):
    a.ld_b_n(5)
    a.label("lp"); a.dec_b(); a.jr_nz("lp")
    a.emit(0x78); a.ld_nn_a(0xC000)       # LD A,B -> 0
    a.ld_a_n(0x77); a.ldh_n_a(0x80)       # LDH (0x80),A
    a.ldh_a_n(0x80); a.ld_nn_a(0xC001)    # -> 0x77


def t_rotate(a):
    a.ld_a_n(0x81); a.emit(0x07)          # RLCA -> 0x03, C=1
    a.ld_nn_a(0xC000)
    store_af(a, 0xC001)                   # F=0x10


def t_cb_rr(a):
    # Regression: the opcode-table builder's loop variable `rr` shadowed
    # the rotate-right function `rr`, so cbshift[4] held a number and every
    # CB 0x18..0x1F (RR r) crashed with "attempt to call a number value".
    a.ld_a_n(0x81); a.emit(0x37)          # SCF (carry=1)
    a.emit(0xCB, 0x1F)                    # RR A -> 0xC0, carry=1
    a.ld_nn_a(0xC000)
    a.emit(0x0E, 0x02)                    # LD C,0x02
    a.emit(0xCB, 0x19)                    # RR C -> 0x81, carry=0
    a.emit(0x79)                          # LD A,C
    a.ld_nn_a(0xC001)


def t_stat_lcd_off(a):
    # Regression: with the LCD off, STAT must read mode 0. The PPU left a
    # stale mode behind, so 2048-gb spun forever polling STAT for mode 0
    # after turning the LCD off (its VRAM-copy loop) and never drew a frame.
    a.ld_a_n(0x47); a.ldh_n_a(0x40)       # LCDC off
    a.label("poll")
    a.ldh_a_n(0x41); a.and_n(0x03)        # STAT mode bits
    a.jr_nz("poll")                       # loop while mode != 0
    a.ld_a_n(0x42); a.ld_nn_a(0xC000)


snippet_test("ADD flags (0x3C+0xC6)", t_add_flags, {0xC000: 0x02, 0xC001: 0x30})
snippet_test("DAA (0x15+0x27)", t_daa, {0xC000: 0x42})
snippet_test("CB SET/BIT/SWAP", t_cb, {0xC000: 0x08, 0xC001: 0xB0, 0xC002: 0xC3})
snippet_test("SUB/SBC flags", t_sub_sbc, {0xC000: 0xF0, 0xC001: 0x50, 0xC002: 0xFF, 0xC003: 0x70})
snippet_test("ADD HL,HL", t_16bit, {0xC000: 0x24, 0xC001: 0x68})
snippet_test("CALL/RET + stack", t_call_stack, {0xC000: 0x5A, 0xC001: 0xBE, 0xC002: 0xEF})
snippet_test("DJNZ-style loop + LDH", t_loop_ldh, {0xC000: 0x00, 0xC001: 0x77})
snippet_test("RLCA", t_rotate, {0xC000: 0x03, 0xC001: 0x10})
snippet_test("CB RR A / RR C", t_cb_rr, {0xC000: 0xC0, 0xC001: 0x81})
snippet_test("STAT mode 0 with LCD off", t_stat_lcd_off, {0xC000: 0x42})

# ---------------- boot state ---------------------------------------------------
rom = build_test_rom()
gb = make_gb(rom)
r = gb.regs()  # keys are bytes under encoding=None
check("boot regs", r[b"pc"] == 0x100 and r[b"a"] == 0x01 and r[b"f"] == 0xB0
      and r[b"b"] == 0 and r[b"c"] == 0x13 and r[b"d"] == 0 and r[b"e"] == 0xD8
      and r[b"h"] == 0x01 and r[b"l"] == 0x4D and r[b"sp"] == 0xFFFE,
      str(dict(r)))

# ---------------- frame render -------------------------------------------------
t0 = time.time()
for _ in range(4):
    gb.run_frame()
    gb.render()
dt = (time.time() - t0) / 4
check("4 frames run", gb.frame_count() == 4, f"frame_count={gb.frame_count()}")
# The counter increments after LY leaves 144, so it lags one frame behind.
check("frame counter in WRAM", wram(gb, 0xC000) == 3, f"got {wram(gb, 0xC000)}")
fb = gb.fb
row0 = [fb[i + 1] for i in range(160)]
row1 = [fb[8 * 160 + i + 1] for i in range(160)]  # y=8: second tile row
check("row 0 solid colour 3", all(v == 3 for v in row0), f"row0 set={set(row0)}")
check("row 1 checker 1/2", row1[:8] == [1, 2, 1, 2, 1, 2, 1, 2], str(row1[:8]))
print(f"frame time on PC (lupa): {dt*1000:.1f} ms/frame")

# PNG of the rendered frame (PIL lives in system python, not the lupa venv)
png = RT.eval("PNG.encode")(fb)
open("/tmp/test_frame.png", "wb").write(png)
import subprocess
r = subprocess.run(["python3", "-c",
                    "from PIL import Image; im=Image.open('/tmp/test_frame.png'); px=im.load(); "
                    "print(im.size, px[0,0], px[0,8], px[1,8])"],
                   capture_output=True, text=True)
out = r.stdout.strip()
# Row 0 is shade 3 (darkest) -> black 0; checker shades 1,2 -> 170,85.
# (GB shade 0 is lightest; the encoder once had this backwards.)
check("rendered PNG decodes", out == "(160, 144) 0 170 85", out or r.stderr.strip())

# ---------------- cycle slicing (device tick model) ----------------------------
# The device advances the CPU in small run_cycles slices per 100 ms tick
# instead of whole frames: a whole Lua frame can block the ESP32-S3 for
# hundreds of ms, which froze input and redraws and looked like a stuck
# loading screen. Slicing must produce exactly the same emulation as
# run_frame: one VBlank per 70224 cycles, frame_count advancing by 1.
gb_s = make_gb(build_test_rom())
total = 0
slices = 0
while gb_s.frame_count() == 0 and slices < 100:
    total += gb_s.run_cycles(4000)
    slices += 1
    if gb_s.frame_ready():
        break
check("sliced run reaches one frame", gb_s.frame_count() == 1,
      f"frame_count={gb_s.frame_count()} slices={slices}")
# First VBlank lands at LY=144, i.e. 144*456 = 65664 cycles into the
# frame (later frames take the full 70224); a slice may overshoot by <4000.
check("sliced run takes ~one frame of cycles", 65000 <= total <= 70000,
      f"total={total}")
check("frame_ready clears on read", gb_s.frame_ready() is False)
gb_s.render()
fb_s = gb_s.fb
check("sliced frame renders test pattern",
      all(v == 3 for v in [fb_s[i + 1] for i in range(160)]),
      f"row0 set={set(fb_s[i + 1] for i in range(160))}")
# Slicing across a frame boundary: a second frame completes the same way.
while gb_s.frame_count() == 1 and slices < 200:
    total += gb_s.run_cycles(4000)
    slices += 1
    if gb_s.frame_ready():
        break
check("sliced run reaches a second frame", gb_s.frame_count() == 2,
      f"frame_count={gb_s.frame_count()}")

# ---------------- HALT fast-forward -------------------------------------------
# A game that HALTs waiting for VBlank spends ~97% of its steps halted.
# halt_skip() jumps to the next event (line/mode boundary, DIV or timer
# tick) instead of stepping 4 cycles at a time; the wake must land on
# exactly the same cycle, so a sliced run and whole-frame runs must
# agree on frame_count, cycles (within one slice of overshoot), the
# VBlank wake counter (within 1: the last slice may run past the VBlank
# and service its interrupt, whole-frame runs stop at it), and the
# rendered picture.
def build_halt_rom():
    a = Asm()
    a.ld_a_n(0xE4); a.ldh_n_a(0x47)          # BGP = 11100100
    a.ld_a_n(0x91); a.ldh_n_a(0x40)          # LCDC on, BG on
    # tile 1 @ 0x8010: 16 x 0xFF (solid colour 3); tilemap row 0 = tile 1
    a.ld_hl_nn(0x8010); a.ld_b_n(16); a.ld_a_n(0xFF)
    a.label("t1"); a.ld_hl_a(); a.dec_b(); a.jr_nz("t1")
    a.ld_hl_nn(0x9800); a.ld_b_n(32); a.ld_a_n(0x01)
    a.label("m1"); a.ld_hl_a(); a.dec_b(); a.jr_nz("m1")
    a.ld_a_n(0); a.ld_nn_a(0xC000)           # wake counter = 0
    a.ld_a_n(0x01); a.ld_nn_a(0xFFFF)        # IE = VBlank only
    a.emit(0xFB)                            # EI
    a.label("loop"); a.halt()
    a.ld_hl_nn(0xC000); a.inc_hl_mem()       # counter++ per VBlank wake
    a.emit(0x18); a._rel("loop")             # JR loop
    a.resolve()
    rom = bytearray(build_rom(a))
    rom[0x40] = 0xD9                         # RETI at the VBlank vector
    return bytes(rom)

def fb_list(g):
    return [g.fb[i + 1] for i in range(160 * 144)]

halt_rom = build_halt_rom()
gb_h1 = make_gb(halt_rom)
for _ in range(5):
    gb_h1.run_frame()
    gb_h1.render()
gb_h2 = make_gb(halt_rom)
while gb_h2.frame_count() < 5:
    gb_h2.run_cycles(4000)
gb_h2.render()
check("halt: sliced and whole-frame agree on frame_count",
      gb_h1.frame_count() == gb_h2.frame_count() == 5,
      f"{gb_h1.frame_count()} vs {gb_h2.frame_count()}")
check("halt: cycles agree within one slice",
      abs(gb_h1.cycles() - gb_h2.cycles()) <= 4100,
      f"{gb_h1.cycles()} vs {gb_h2.cycles()}")
check("halt: VBlank wake counter agrees within 1",
      abs(wram(gb_h1, 0xC000) - wram(gb_h2, 0xC000)) <= 1,
      f"{wram(gb_h1, 0xC000)} vs {wram(gb_h2, 0xC000)}")
check("halt: wake counter advances (game is not stuck halted)",
      wram(gb_h2, 0xC000) >= 4, f"got {wram(gb_h2, 0xC000)}")
check("halt: rendered picture identical",
      fb_list(gb_h1) == fb_list(gb_h2))
check("halt: row 0 solid colour 3",
      all(v == 3 for v in fb_list(gb_h2)[:160]))

# ---------------- dirty render -------------------------------------------------
# render() returns whether it redrew: a second render with no intervening
# VRAM/OAM/display-register write is skipped, and any such write makes
# the next render run again. (A static title screen then costs no render
# and no PNG on the device.)
gb_d = make_gb(build_test_rom())
for _ in range(2):
    gb_d.run_frame()
check("dirty: first render runs", gb_d.render() is True)
check("dirty: second render skipped", gb_d.render() is False)
check("dirty: third render skipped", gb_d.render() is False)
gb_d.write(0x8000, gb_d.read(0x8000))  # same VRAM value back: still dirty
check("dirty: VRAM write re-arms render", gb_d.render() is True)
check("dirty: render skipped again after", gb_d.render() is False)
gb_d.write(0xFF47, 0xE4)               # palette register write re-arms
check("dirty: palette write re-arms render", gb_d.render() is True)
gb_d.write(0xFF40, 0x00)               # LCDC off
check("dirty: LCD-off render returns false", gb_d.render() is False)

# ---------------- joypad -------------------------------------------------------
# NOTE: lupa with encoding=None passes Python str as a non-string object, so
# button names must be bytes here (on device, main.lua uses real Lua strings).
gb.set_button(b"a", True)
for _ in range(2):
    gb.run_frame()
    gb.render()
check("A button seen by game", wram(gb, 0xC001) == 1, f"got {wram(gb, 0xC001)}")
gb.set_button(b"a", False)

# ---------------- save state round-trip ----------------------------------------
gb2 = make_gb(build_test_rom())
gb2.run_frame(); gb2.render()
gb2.run_frame(); gb2.render()
st = gb2.save_state()
cnt_before = wram(gb2, 0xC000)
gb2.run_frame(); gb2.render()
gb2.run_frame(); gb2.render()
assert wram(gb2, 0xC000) == cnt_before + 2
ok = gb2.load_state(st)  # success returns a single true
check("load_state ok", ok is True, str(ok))
check("state restores counter", wram(gb2, 0xC000) == cnt_before,
      f"got {wram(gb2, 0xC000)} want {cnt_before}")
check("state restores frame_count", gb2.frame_count() == 2, f"got {gb2.frame_count()}")
bad = gb2.load_state(b"junk")  # failure returns (nil, message) as a tuple
check("bad state rejected", bad[0] is None, str(bad))

# ---------------- battery RAM (MBC1) -------------------------------------------
a = Asm()
a.ld_a_n(0x0A); a.ld_nn_a(0x0000)          # RAM enable
a.ld_a_n(0x55); a.ld_nn_a(0xA000)          # write ERAM
a.halt()
a.resolve()
rom3 = build_rom(a, cart_type=0x03, ram_size=0x01)
gb3 = make_gb(rom3)
run_until_halt(gb3)
check("ERAM write visible", gb3.read(0xA000) == 0x55, f"got {gb3.read(0xA000)}")
sav = gb3.save_battery()
check("battery save size", sav is not None and len(sav) == 2048, f"len={None if sav is None else len(sav)}")
check("battery save content", sav is not None and sav[0] == 0x55)
gb3.write(0xA000, 0x00)
check("battery load restores", gb3.load_battery(sav) and gb3.read(0xA000) == 0x55)

print()
if FAILURES:
    print(f"{len(FAILURES)} FAILURES: {FAILURES}")
    sys.exit(1)
print("ALL TESTS PASSED")
