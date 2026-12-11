#!/usr/bin/env python3
"""Input + palette regression tests (device bugs found 11 Dec 2026).

Why this file exists: the old suites passed while the games did not
respond to buttons on the real reader and the picture looked inverted.
Two reasons, both now covered here:

1. The play-tests injected inputs straight into the core
   (gb.set_button + run_frame), bypassing the whole UI chain
   (host pointer/key event -> main.lua -> core joypad -> game polling
   JOYP), and the one joypad unit test used a homebrew test ROM that
   selected the joypad nibble with the same wrong selection value the
   core implemented -- so core and test agreed with each other and both
   disagreed with real hardware. The JOYP checks below use the real
   hardware selection values a game writes (0x20 = directions,
   0x10 = buttons), and the end-to-end checks drive real ROMs through
   host-style events at the real button coordinates and assert the
   *game* responds (2048 title -> board -> tile move; Tuff title ->
   gameplay), including with a frozen host clock, where a tick only
   advances 20,000 cycles and a "~2 tick" press is shorter than one
   emulated frame -- shorter than the game's once-per-frame poll.

2. Shade ordering: GB shade 0 is the lightest and 3 the darkest, but
   the PNG encoder mapped shade 0 -> black and 3 -> white, inverting
   every frame in both 1-bit and 8-bit. The palette checks below pin
   BGP/OBP remapping and the PNG light/dark polarity.

Run: /tmp/luatest-venv/bin/python tests/test_input.py
"""
import os
import struct
import subprocess
import sys
import zlib

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(HERE)
sys.path.insert(0, "tools")
sys.path.insert(0, "tests")
from lupa import lua55
from make_test_rom import build as build_test_rom
import test_ui  # for MOCK_LUA (importing it does not run its main)

FAILURES = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  -- {detail}"))
    if not cond:
        FAILURES.append(name)


# ---------------------------------------------------------------- core setup

RT = lua55.LuaRuntime(encoding=None)
RT.execute(open("gameboy/src/gbcore.lua", encoding="utf-8").read()
           .replace("return GB", "_G.GB = GB"))
RT.execute(open("gameboy/src/gbpng.lua", encoding="utf-8").read()
           .replace("return PNG", "_G.PNG = PNG"))


class Loader:
    def __init__(self, rom):
        self.rom = rom

    def bank(self, i):
        s = self.rom[i * 16384:(i + 1) * 16384]
        return s if s else b"\x00" * 16384


def make_gb(rom):
    hdr = RT.eval("function(t, r, s) return { type = t, rom_size = r, ram_size = s } end")(
        rom[0x147], rom[0x148], rom[0x149])
    return RT.eval("GB.new")(Loader(rom), hdr)


def decode_png(png):
    """Decode our stored-block grayscale PNGs. Returns (bit_depth, rows)
    where rows are lists of gray values 0..255 (1-bit expanded to 0/255)."""
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat, depth, w, h = 8, b"", None, None, None
    while pos < len(png):
        ln = struct.unpack(">I", png[pos:pos + 4])[0]
        kind = png[pos + 4:pos + 8]
        data = png[pos + 8:pos + 8 + ln]
        if kind == b"IHDR":
            w, h, depth = struct.unpack(">IIB", data[:9])
        elif kind == b"IDAT":
            idat += data
        pos += 12 + ln
    raw = zlib.decompress(idat)
    rows = []
    if depth == 8:
        stride = w + 1
        for y in range(h):
            rows.append(list(raw[y * stride + 1:(y + 1) * stride]))
    else:
        stride = (w + 7) // 8 + 1
        for y in range(h):
            row = []
            for x in range(w):
                byte = raw[y * stride + 1 + x // 8]
                row.append(255 if byte & (0x80 >> (x % 8)) else 0)
            rows.append(row)
    return depth, rows


# ---------------------------------------------------------------- JOYP unit
# Real hardware (Pan Docs, JOYP $FF00):
#   bit 5 (P15) low selects the action buttons (A/B/Select/Start)
#   bit 4 (P14) low selects the directions (Right/Left/Up/Down)
#   bits 3..0 are active-low: Down/Start, Up/Select, Left/B, Right/A.
# So a game writes 0x20 to read directions and 0x10 to read buttons.
# The core originally had the two selection bits swapped, and the
# homebrew test ROM wrote the same swapped value, hiding it.

def joyp(gb, sel):
    gb.write(0xFF00, sel)
    return gb.read(0xFF00)


def test_joypad():
    gb = make_gb(build_test_rom())
    dirs = [("right", 0x01), ("left", 0x02), ("up", 0x04), ("down", 0x08)]
    btns = [("a", 0x01), ("b", 0x02), ("select", 0x04), ("start", 0x08)]

    check("joyp: nothing pressed, directions selected",
          joyp(gb, 0x20) == 0xEF, f"got 0x{joyp(gb, 0x20):02X}")
    check("joyp: nothing pressed, buttons selected",
          joyp(gb, 0x10) == 0xDF, f"got 0x{joyp(gb, 0x10):02X}")
    check("joyp: nothing pressed, neither selected",
          joyp(gb, 0x30) == 0xFF, f"got 0x{joyp(gb, 0x30):02X}")
    check("joyp: nothing pressed, both selected",
          joyp(gb, 0x00) == 0xCF, f"got 0x{joyp(gb, 0x00):02X}")

    for name, bit in dirs:
        gb.set_button(name.encode(), True)
        v_dir = joyp(gb, 0x20)     # directions selected: bit must be low
        v_btn = joyp(gb, 0x10)     # buttons selected: must NOT leak through
        v_both = joyp(gb, 0x00)    # both selected: AND of the two groups
        gb.set_button(name.encode(), False)
        check(f"joyp: {name} low when directions selected (0x20)",
              v_dir == 0xE0 | (0x0F & ~bit), f"got 0x{v_dir:02X}")
        check(f"joyp: {name} not visible in buttons group (0x10)",
              v_btn == 0xDF, f"got 0x{v_btn:02X}")
        check(f"joyp: {name} low when both selected (0x00)",
              v_both == 0xC0 | (0x0F & ~bit), f"got 0x{v_both:02X}")

    for name, bit in btns:
        gb.set_button(name.encode(), True)
        v_btn = joyp(gb, 0x10)
        v_dir = joyp(gb, 0x20)
        v_both = joyp(gb, 0x00)
        gb.set_button(name.encode(), False)
        check(f"joyp: {name} low when buttons selected (0x10)",
              v_btn == 0xD0 | (0x0F & ~bit), f"got 0x{v_btn:02X}")
        check(f"joyp: {name} not visible in directions group (0x20)",
              v_dir == 0xEF, f"got 0x{v_dir:02X}")
        check(f"joyp: {name} low when both selected (0x00)",
              v_both == 0xC0 | (0x0F & ~bit), f"got 0x{v_both:02X}")

    # Two buttons from different groups at once, both selected.
    gb.set_button(b"right", True)
    gb.set_button(b"start", True)
    v = joyp(gb, 0x00)
    check("joyp: right+start both selected = AND of groups",
          v == 0xC0 | (0x0F & ~0x01 & ~0x08), f"got 0x{v:02X}")
    gb.set_button(b"right", False)
    gb.set_button(b"start", False)

    # Joypad interrupt (IF bit 4): fires when a selected line goes low,
    # whether the press happens while selected or the group is selected
    # while the button is already held. Not when the other group is
    # selected, and not on release.
    def if_bit():
        return gb.read(0xFF0F) & 0x10

    gb.write(0xFF0F, 0x00)
    joyp(gb, 0x10)                       # buttons selected
    gb.set_button(b"a", True)
    check("joyp irq: A press while buttons selected fires IF.4",
          if_bit() != 0, f"IF=0x{gb.read(0xFF0F):02X}")
    gb.set_button(b"a", False)
    gb.write(0xFF0F, 0x00)
    gb.set_button(b"a", True)            # still buttons selected -> fires
    gb.write(0xFF0F, 0x00)
    gb.set_button(b"a", False)
    check("joyp irq: release does not fire IF.4", if_bit() == 0,
          f"IF=0x{gb.read(0xFF0F):02X}")
    joyp(gb, 0x20)                       # directions selected
    gb.set_button(b"a", True)            # A is in the unselected group
    check("joyp irq: A press while directions selected does not fire",
          if_bit() == 0, f"IF=0x{gb.read(0xFF0F):02X}")
    joyp(gb, 0x10)                       # selecting buttons pulls line low
    check("joyp irq: selecting held button's group fires IF.4",
          if_bit() != 0, f"IF=0x{gb.read(0xFF0F):02X}")
    gb.set_button(b"a", False)
    gb.write(0xFF0F, 0x00)
    joyp(gb, 0x10)
    gb.set_button(b"down", True)         # direction, unselected group
    check("joyp irq: Down press while buttons selected does not fire",
          if_bit() == 0, f"IF=0x{gb.read(0xFF0F):02X}")
    gb.set_button(b"down", False)


# ---------------------------------------------------------------- palettes
# GB shade 0 = lightest ... 3 = darkest. BGP maps colour index -> shade.
# Identity BGP 0xE4: index i -> shade i. Fully inverted BGP 0x1B
# (0b00011011): index 0->3, 1->2, 2->1, 3->0.
# The homebrew test ROM draws row 0 solid colour index 3 and row 1
# alternating colour indices 1,2,1,2... with BGP=0xE4.

def test_palettes():
    gb = make_gb(build_test_rom())
    for _ in range(3):
        gb.run_frame()
    gb.render()
    check("palette: identity BGP row0 fb shade 3 (darkest)",
          gb.fb[1] == 3, f"got {gb.fb[1]}")
    check("palette: identity BGP checker fb shades 1,2",
          (gb.fb[1281], gb.fb[1282]) == (1, 2),
          f"got {gb.fb[161]},{gb.fb[162]}")

    depth, rows = decode_png(RT.eval("PNG.encode")(gb.fb))
    check("png8: darkest shade is black (0), not white",
          rows[0][0] == 0, f"got {rows[0][0]}")
    check("png8: shade1 lighter than shade2 (170 > 85)",
          (rows[8][0], rows[8][1]) == (170, 85),
          f"got {rows[1][0]},{rows[1][1]}")
    depth1, rows1 = decode_png(RT.eval("PNG.encode1bit")(gb.fb))
    check("png1: darkest shade is black (bit 0)",
          rows1[0][0] == 0 and rows1[0][80] == 0,
          f"got {rows1[0][0]},{rows1[0][80]}")

    # Inverted BGP: the same tiles must remap.
    gb.write(0xFF47, 0x1B)
    gb.render()
    check("palette: inverted BGP row0 fb shade 0 (lightest)",
          gb.fb[1] == 0, f"got {gb.fb[1]}")
    check("palette: inverted BGP checker fb shades 2,1",
          (gb.fb[1281], gb.fb[1282]) == (2, 1),
          f"got {gb.fb[161]},{gb.fb[162]}")
    _, rows = decode_png(RT.eval("PNG.encode")(gb.fb))
    check("png8: inverted BGP row0 is white (255)",
          rows[0][0] == 255, f"got {rows[0][0]}")
    _, rows1 = decode_png(RT.eval("PNG.encode1bit")(gb.fb))
    check("png1: inverted BGP row0 is white (bit 1)",
          rows1[0][0] == 255 and rows1[0][80] == 255,
          f"got {rows1[0][0]},{rows1[0][80]}")

    # A fade-style palette (all indices -> shade 0, then -> shade 3)
    # must actually change the picture: palettes are not hardcoded.
    gb.write(0xFF47, 0x00)
    gb.render()
    check("palette: BGP 0x00 all lightest", gb.fb[1] == 0 and gb.fb[1281] == 0,
          f"got {gb.fb[1]},{gb.fb[1281]}")
    gb.write(0xFF47, 0xFF)
    gb.render()
    check("palette: BGP 0xFF all darkest", gb.fb[1] == 3 and gb.fb[1281] == 3,
          f"got {gb.fb[1]},{gb.fb[1281]}")

    # Sprite palettes OBP0/OBP1: solid colour-3 sprite over row 0.
    # OBP0 maps index3 -> shade0; OBP1 is identity (index3 -> shade3).
    gb.write(0xFF47, 0xE4)               # BG identity: row0 shade 3
    gb.write(0xFF48, 0x3F)               # OBP0: index3 -> 0
    gb.write(0xFF49, 0xE4)               # OBP1: identity
    gb.write(0xFF40, 0x93)               # LCD on, BG on, sprites on
    for addr, val in [(0xFE00, 16), (0xFE01, 8), (0xFE02, 1), (0xFE03, 0x00)]:
        gb.write(addr, val)              # sprite 0 at (0,0), tile 1, OBP0
    gb.render()
    check("palette: OBP0 sprite shade 0 over BG shade 3",
          gb.fb[1] == 0, f"got {gb.fb[1]}")
    gb.write(0xFE03, 0x10)               # same sprite, OBP1
    gb.render()
    check("palette: OBP1 sprite shade 3 over BG shade 3",
          gb.fb[1] == 3, f"got {gb.fb[1]}")

    # 1-bit and 8-bit PNGs of the same frame agree on light vs dark:
    # solid frames of each shade, mean brightness strictly decreasing.
    means8, means1 = [], []
    for shade in range(4):
        fb = RT.eval("function(v) local t = {} for i = 1, 23040 do t[i] = v end return t end")(shade)
        _, r8 = decode_png(RT.eval("PNG.encode")(fb))
        _, r1 = decode_png(RT.eval("PNG.encode1bit")(fb))
        means8.append(sum(sum(r) for r in r8) / (160 * 144))
        means1.append(sum(sum(r) for r in r1) / (160 * 144))
    check("png8: shade means 255,170,85,0 (0 lightest)",
          means8 == [255, 170, 85, 0], f"got {means8}")
    check("png1: shade means strictly decreasing, ends 255/0",
          means1[0] == 255 and means1[3] == 0
          and means1[0] > means1[1] > means1[2] > means1[3],
          f"got {means1}")


# ---------------------------------------------------------------- UI end-to-end

# Button zone centres (main.lua ZONES, 480x800 layout).
ZONE = {
    "up": (132, 560), "left": (68, 624), "right": (196, 624),
    "down": (132, 688), "a": (414, 598), "b": (322, 686),
    "select": (90, 762), "start": (210, 762),
}


class UI:
    """One fresh mocked host + bundled index.lua, one ROM loaded."""

    def __init__(self, rom_name, rom_bytes, freeze_clock=False):
        subprocess.run([sys.executable, "gameboy/bundle.py"], check=True,
                       cwd=HERE, capture_output=True)
        self.rt = lua55.LuaRuntime(encoding=None)
        self.rt.execute(test_ui.MOCK_LUA)
        self.rt.execute(open("gameboy/index.lua", encoding="utf-8").read())
        self.rt.execute("""
          function FBHASH(gb)
            local h = 0
            for i = 1, 23040 do h = (h * 31 + gb.fb[i]) % 1000000007 end
            return h
          end
          function FBSUM(gb)
            local s = 0
            for i = 1, 23040 do s = s + gb.fb[i] end
            return s
          end
          RECTN = 0
          CANVAS = {
            clear = function() end,
            text = function() end,
            rect = function() RECTN = RECTN + 1 end,
            line = function() end,
            image = function() end,
          }
        """)
        self.rt.globals()[b"FILES"][rom_name.encode()] = rom_bytes
        if freeze_clock:
            self.rt.globals()[b"_FREEZE_CLOCK"] = True
        self.api = self.rt.eval("__TEST.api")
        self.rt.eval("on_load")(self.rt.globals()[b"ctx"])
        self.rt.eval("TAP")(100, 110)    # tap the ROM row
        assert self.api[b"screen"]() == b"play", self.api[b"screen"]()

    @property
    def gb(self):
        return self.api[b"gb"]()

    def ticks(self, n):
        self.rt.eval("TICKS")(n)

    def tick_to_frame(self, target, max_ticks=4000):
        n = 0
        while self.gb.frame_count() < target and n < max_ticks:
            self.ticks(5)
            n += 5
        return self.gb.frame_count()

    def hash(self):
        return self.rt.eval("FBHASH")(self.gb)

    def fbsum(self):
        return self.rt.eval("FBSUM")(self.gb)

    def tap_nil(self, btn):
        x, y = ZONE[btn]
        self.rt.eval("TAPNIL")(x, y)

    def quick_press(self, btn):
        """Pointer down+up with no tick in between (a fast finger tap)."""
        x, y = ZONE[btn]
        self.rt.eval("PDOWN")(x, y)
        self.rt.eval("PUP")(x, y)

    def key_tap(self, key):
        self.rt.eval("KEY")(key.encode(), b"down")
        self.rt.eval("KEY")(key.encode(), b"up")

    def swipe(self, direction):
        self.rt.eval("on_input")(None, self.rt.eval(
            "function(d) return { type = 'pointer', phase = 'up',"
            " gesture = 'swipe_' .. d, x = 240, y = 300 } end")(direction.encode()))

    def joyp(self, sel):
        self.gb.write(0xFF00, sel)
        return self.gb.read(0xFF00)

    def rect_count(self):
        self.rt.globals()[b"RECTN"] = 0
        self.rt.eval("on_draw")(None, self.rt.globals()[b"CANVAS"])
        return self.rt.globals()[b"RECTN"]


def test_ui_duration_and_highlight():
    """A tap must stay pressed for at least ~2 emulated frames, however
    it arrived, or a once-per-frame joypad poll can miss it entirely.
    With the mock clock each tick advances 20,000 cycles (< 1/3 frame),
    so the old ~2-tick release landed well inside one frame."""
    ui = UI("test.gb", build_test_rom())
    ui.ticks(30)

    base_rects = ui.rect_count()
    ui.tap_nil("start")
    check("ui: tapped Start zone highlights",
          ui.rect_count() > base_rects, "no extra rects drawn")
    ui.ticks(2)                          # old release point
    check("ui: tap-up Start still held after 2 ticks",
          ui.joyp(0x10) == 0xD7, f"got 0x{ui.joyp(0x10):02X}")
    ui.ticks(14)                         # > 2 emulated frames of cycles
    check("ui: tap-up Start eventually releases",
          ui.joyp(0x10) == 0xDF, f"got 0x{ui.joyp(0x10):02X}")
    check("ui: Start highlight clears after release",
          ui.rect_count() == base_rects, "highlight stuck")

    ui.quick_press("a")                  # down+up, no tick between
    ui.ticks(2)
    check("ui: quick down+up A still held after 2 ticks",
          ui.joyp(0x10) == 0xDE, f"got 0x{ui.joyp(0x10):02X}")
    ui.ticks(14)
    check("ui: quick down+up A eventually releases",
          ui.joyp(0x10) == 0xDF, f"got 0x{ui.joyp(0x10):02X}")

    ui.key_tap("right")                  # side button, down+up at once
    ui.ticks(2)
    check("ui: side-key Right still held after 2 ticks",
          ui.joyp(0x20) == 0xEE, f"got 0x{ui.joyp(0x20):02X}")
    ui.ticks(14)
    check("ui: side-key Right eventually releases",
          ui.joyp(0x20) == 0xEF, f"got 0x{ui.joyp(0x20):02X}")

    ui.swipe("up")
    ui.ticks(2)
    check("ui: swipe Up still held after 2 ticks",
          ui.joyp(0x20) == 0xEB, f"got 0x{ui.joyp(0x20):02X}")
    ui.ticks(14)
    check("ui: swipe Up eventually releases",
          ui.joyp(0x20) == 0xEF, f"got 0x{ui.joyp(0x20):02X}")

    # A genuine hold: pressed while held, released promptly on lift
    # (minimum duration already served during the hold).
    x, y = ZONE["a"]
    ui.rt.eval("PDOWN")(x, y)
    ui.ticks(20)
    check("ui: held A seen by game", ui.joyp(0x10) == 0xDE,
          f"got 0x{ui.joyp(0x10):02X}")
    ui.rt.eval("PUP")(x, y)
    ui.ticks(2)
    check("ui: held A releases promptly on lift",
          ui.joyp(0x10) == 0xDF, f"got 0x{ui.joyp(0x10):02X}")


def test_ui_2048():
    """2048 through the real UI path, frozen host clock: title screen
    is static, tap-up Start must reach the board, a swipe must move
    tiles. This is the exact shape of Landa's device report."""
    rom = open("tests/roms/2048.gb", "rb").read()
    ui = UI("2048.gb", rom, freeze_clock=True)
    ui.tick_to_frame(90)
    title = ui.hash()
    ui.ticks(40)
    check("2048 ui: title screen static before input",
          ui.hash() == title, "title changed with no input")
    ui.tap_nil("start")
    ui.tick_to_frame(ui.gb.frame_count() + 90)
    board = ui.hash()
    check("2048 ui: tap-up Start leaves title (board appears)",
          board != title, "still on title after Start")
    # Let the board settle, then swipe: tiles must move.
    for _ in range(20):
        ui.tick_to_frame(ui.gb.frame_count() + 30)
        if ui.hash() == board:
            break
        board = ui.hash()
    ui.swipe("left")
    ui.tick_to_frame(ui.gb.frame_count() + 90)
    check("2048 ui: swipe Left moves tiles",
          ui.hash() != board, "board unchanged after swipe")
    board = ui.hash()
    for _ in range(20):
        ui.tick_to_frame(ui.gb.frame_count() + 30)
        if ui.hash() == board:
            break
        board = ui.hash()
    ui.tap_nil("down")
    ui.tick_to_frame(ui.gb.frame_count() + 90)
    check("2048 ui: tap Down moves tiles",
          ui.hash() != board, "board unchanged after Down tap")


def test_ui_tuff():
    """Tuff title -> gameplay via a quick on-screen A tap, and again
    via the side OK key, in two fresh hosts."""
    rom = open("tests/roms/tuff.gb", "rb").read()
    for label, act in [("quick A tap", lambda ui: ui.quick_press("a")),
                       ("side OK key", lambda ui: ui.key_tap("ok"))]:
        ui = UI("tuff.gb", rom)
        ui.tick_to_frame(300)
        title_sum = ui.fbsum()
        act(ui)
        ui.tick_to_frame(ui.gb.frame_count() + 180)
        check(f"tuff ui: {label} leaves title (gameplay)",
              ui.fbsum() > 30000 and title_sum < 20000,
              f"title sum {title_sum}, after {ui.fbsum()}")


def main():
    test_joypad()
    test_palettes()
    test_ui_duration_and_highlight()
    test_ui_2048()
    test_ui_tuff()
    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILURES: {FAILURES}")
        sys.exit(1)
    print("ALL INPUT TESTS PASSED")


if __name__ == "__main__":
    main()
