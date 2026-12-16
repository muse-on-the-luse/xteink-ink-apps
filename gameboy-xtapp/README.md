# Game Boy emulator — xtapp for the Xteink X4 Pro

A clean-room Game Boy emulator as an installable `.xtapp` for the Xteink X4 Pro
running stock XTOS Licorice firmware. **No custom firmware, no flashing.**
The emulator core (`gameboy/src/gbcore.lua`) was written from Game Boy hardware
architecture knowledge; it contains no code copied from any existing emulator.

## What you get

- `gameboy.xtapp` — the installable package, built with the community
  `xtpack.py` packer (Licorice format, encrypted for the XTOS device key).
  Manifest: `app_id` "gameboy", API 2.0, no permissions.
- `gameboy/` — the app sources: `src/gbcore.lua` (CPU + PPU + MBCs),
  `src/gbpng.lua` (PNG encoder), `src/main.lua` (UI glue), `index.lua`
  (generated bundle), `manifest.json`, `icon.png`.
- `tools/split_rom.py` — splits ROMs over 256 KB into 16 KB bank files.
- `tests/` — CPU/PPU unit tests (`test_gb.py`), mocked-host UI tests
  (`test_ui.py`), input/palette regression tests (`test_input.py`:
  JOYP hardware semantics, BGP/OBP + PNG shade polarity, and real ROMs
  driven end-to-end through host-style pointer/key events),
  frame-skip/APU tests (`test_frameskip.py`), real-ROM
  play-tests (`playtest_roms.py`), and the
  open-source test ROMs themselves (`tests/roms/`, see its README for
  licences). No ROM is bundled into the `.xtapp`.
- `build.sh` — rebuilds everything, runs the tests, packs and verifies.

## Install (on the X4 Pro)

1. Connect the reader over USB and copy `gameboy.xtapp` to the **root of the
   SD card**.
2. On the reader, open **All Files** with the **All** filter (Books / Images /
   Other hide the package). Tap `gameboy.xtapp`, confirm "Install this
   package?" — toast "Installed".
3. Unlock the hidden menu once: Settings → About → tap **Model** ten times,
   each tap less than two seconds after the previous one. The side drawer then
   has an **Ink App** row.
4. Drawer → Ink App → tap **Game Boy**.

## Leaving the app (the X4 Pro has no Back button)

- **In the app:** tap the boxed **Exit** button at the bottom right of the
  ROM list, or open the in-game menu and tap **Exit app**. Both save the
  battery RAM first, then call the host's `ctx:quit()`.
- **System way:** the Home pad (the home area at the bottom of the screen)
  → **Leave app**. Leaving saves the battery RAM on the way out.
- There is no Back button on the X4 Pro, and the app does not rely on one.

## Adding ROMs (you supply your own)

No ROM, BIOS or game file is included — except that four genuinely
open-source homebrew ROMs are provided in `tests/roms/` for testing
(2048, Tobu Tobu Girl, GB-Wordyl, Tuff); copy any of those to the reader
to try the emulator before adding your own dumps. Copy `.gb` files over
USB into **`XTApps/gameboy/files/`** on the SD card (the app also checks
**`AppFiles/gameboy/`**), then open the app — the list is rescanned on
launch, on return to the app, and when you tap the boxed **Refresh list**
button at the bottom of the list screen (well inside the screen edge).

- File names must have **no spaces** — files with spaces in the name do not
  show up in the list at all (the storage API does not return them), so
  rename them on your computer first (e.g. `Tetris.gb`).
- `.gb` and `.gbc` files are listed. Dual-mode `.gbc` games run in DMG
  (black-and-white) mode; CGB-only games are rejected with a clear message.
  `.zip` files are not read — unzip them on your computer first.
- If the list is empty, it says so diagnostically instead of just
  "No ROMs found": it shows both folders, how many files they actually
  contain, the accepted extensions, the no-spaces rule, and the 256 KB
  single-file limit, plus the names of any non-matching files it did find.
  If it says "Files in these folders: 0", the copy went to the wrong place.
- Single-file ROMs up to **256 KB** load directly.
- Larger ROMs: split them first on your computer:
  `python3 tools/split_rom.py game.gb out_dir` — copy the `.b000…` bank files
  and the `.rominfo` manifest into `XTApps/gameboy/files/`.
- Supported mappers: no MBC, MBC1, MBC2, MBC3, MBC5 (incl. battery-backed).
  MBC3's real-time clock is a stub (returns fixed values).
- **Warning:** uninstalling the app deletes `XTApps/gameboy/files/` — your
  ROMs and saves go with it. Back up `.sav` / `.state` files first.

## Controls

- **On-screen:** D-pad (left), A / B (right), Select / Start / Menu (bottom).
  Touch buttons are hold-to-press; sliding your finger between them works.
- **Swipes:** swipe in any direction for a momentary D-pad press.
- Every press — tap, swipe, side key, or a quick touch — is held for at
  least two emulated frames, however fast you tap, so the game's
  once-per-frame joypad poll always sees it even at low frame rates.
  Holding a button longer still works as expected.
- **Side buttons:** up / down / left / right = D-pad, OK = A. (The side
  buttons send duplicate events; the app dedupes them.)
- **Menu:** Resume, Save state, Load state, Save battery, Reset game,
  Change ROM, Exit app, Display (1-bit/8-bit), Frame skip
  (Auto/Off/1/2/3, default Auto — see Performance). The game pauses
  while the menu is open.
  (The old "Back button opens the menu" line was wrong for the X4 Pro —
  there is no Back button; use the on-screen Menu button.)

## Saves

- **Battery saves** (in-game saves for MBC battery RAM): written to
  `<rom>.sav` automatically on leaving the app and every 60 s while playing,
  plus "Save battery" in the menu. Loaded automatically when the ROM starts.
- **Save states:** "Save state" / "Load state" in the menu, stored as
  `<rom>.state`. One slot per ROM.
- The last played ROM resumes automatically on the next start.

## What works / what to expect

- Full DMG CPU (all 256 + 256 CB opcodes), timer, interrupts, LCD/PPU with
  background, window and sprites, scrolling, flipping and priority, joypad,
  DMA, MBC1/2/3/5 with battery RAM, save states.
- Display: 160×144 rendered at 4 shades (GB shade 0 lightest, 3 darkest,
  BGP/OBP palettes applied), scaled 3× to 480×432. The frame is encoded
  as a small grayscale PNG and decoded by the host (one draw call —
  per-pixel drawing is not possible on this host). A dithered 1-bit PNG
  is the default (menu: Display → 8-bit for the finer dither).
- Speed: see "Performance" below. **Frame skipping is on by default**
  (menu: Frame skip → Auto/Off/1/2/3): only every (skip+1)th emulated
  frame is rendered and displayed, so games run much closer to real
  speed instead of slow motion; the picture updates less often.
  Turn-based games (2048, GB-Wordyl, Pokémon-style) are the realistic
  fit; fast action games will feel sluggish. A full e-ink refresh runs
  every 30 frames to clear ghosting.
- **No audio** — the xtapp host exposes no audio API, and the core does
  no APU simulation at all (nothing to skip: writes to $FF10–$FF26 are
  ignored, reads return $FF so NR52 reads APU-on + all channels on,
  wave RAM $FF30–$FF3F is plain storage).

## Performance (measured on PC, Lua 5.5 via lupa)

Per-frame costs from `tests/bench.py` (600 emulated frames per ROM after
warm-up), before → after the 10 Dec 2026 speed work. "Full" is the cost
of one displayed frame (core + render + PNG); the app now defaults to
the 1-bit PNG, so the 1-bit column is the one that matters on device.

| ROM | Core | Render | PNG 8-bit | PNG 1-bit | Full (1-bit) | PC fps |
| --- | --- | --- | --- | --- | --- | --- |
| 2048 | 4.72 → 0.46 ms | 3.52 → 2.09 ms | 4.88 → 4.98 ms | 2.81 → 2.91 ms | 11.05 → 5.46 ms | 90 → 183 |
| Tobu Tobu Girl | 6.45 → 1.65 ms | 3.60 → 2.03 ms | 4.87 → 4.93 ms | 2.70 → 2.75 ms | 12.75 → 6.43 ms | 78 → 156 |
| GB-Wordyl | 5.06 → 1.51 ms | 3.74 → 1.99 ms | 4.87 → 4.96 ms | 2.78 → 2.81 ms | 12.58 → 6.31 ms | 79 → 158 |
| Tuff | 5.69 → 1.33 ms | 6.45 → 2.18 ms | 4.84 → 4.89 ms | 2.70 → 2.69 ms | 14.84 → 6.20 ms | 67 → 161 |
| **Average** | **5.48 → 1.24 ms** | **4.33 → 2.07 ms** | **4.86 → 4.94 ms** | **2.75 → 2.79 ms** | **12.56 → 6.10 ms** | **80 → 164** |

What each change gave (PC, average across the four ROMs — the HALT
figure is measured with the fast-forward disabled, the rest by
before/after):
- **HALT fast-forward — the big one.** Games spend 42–97% of their steps
  halted waiting for the next interrupt; skipping straight to the next
  event (line/mode boundary, DIV or timer tick) instead of stepping
  4 cycles at a time took the core from 5.44 ms to 1.24 ms (2048:
  4.94 → 0.46 ms, 10×; Tobu 3.8×, Wordyl 3.2×, Tuff 4.3×). The wake
  lands on exactly the same cycle, so behaviour is unchanged — verified
  by a dedicated test (`test_gb.py`, "halt: …") that runs a
  HALT-waiting ROM both sliced and whole-frame and compares frame
  count, cycles, wake counter and the rendered picture.
- **Render rewrite — 2.1×.** Background in tile-row runs (a tile row
  decoded once into a reused table and copied 8 pixels at a time,
  reused while the tile id and row repeat), each sprite's row decoded
  once per scanline and stamped, no per-pixel function calls and no
  per-frame allocations: 4.33 → 2.07 ms for a frame that actually
  redraws. A whole-frame **dirty flag** skips the render (and the PNG)
  entirely when VRAM, OAM, DMA or a display register hasn't changed —
  worth ~nothing during active play (these games rewrite something
  every frame) but everything on a static title screen, pause screen
  or text box. There is one subtlety: a frame can complete before the
  game has drawn anything (2048's first VBlank fires before its first
  VRAM writes), so the app still encodes a frame when there is no
  image yet — otherwise the screen would stay blank.
- **1-bit PNG is now the default** (menu: Display → 8-bit for the finer
  dither). The 1-bit encode is ~2.8 ms vs ~4.9 ms for 8-bit and the PNG
  is ~3 KB vs ~23 KB, so the host decodes it faster too — about
  2.1 ms saved per displayed frame. In a normal (non-gray) frame the
  host dithers an 8-bit PNG to 1-bit anyway, so the visible difference
  is a coarser dither pattern. The PNG encoder itself is unchanged
  (8-bit 4.86 → 4.94 ms, 1-bit 2.75 → 2.79 ms — noise).
- **Inlined opcode fetch and register access — ~nothing on real ROMs.**
  The opcode and its two operand bytes now come straight out of the
  cached ROM bank string instead of `rd()` → `rom_byte()` →
  `get_bank()` plus a `rd()` per operand, and the hot handlers (LD r,r′,
  ALU A,r, INC/DEC r, LD r,n, PUSH/POP, LD/INC/DEC rr) use if/elseif
  chains over the captured register index instead of `rget()`/`rset()`/
  `rr16()`/`wr16()`/`push()`/`pop()` calls. Measured with the HALT
  fast-forward disabled, the core moved only 5.48 → 5.44 ms: these
  games spend so much of their time halted that the per-instruction
  savings barely register. Tight non-halting loops improve ~5%
  (micro-benchmarks in `tests/bench.py`), and a game that busy-waits
  instead of halting would benefit more — the code is kept, but it is
  not the win.
- **Frame loop** — the per-tick cycle cap rose from 60,000 to 210,672
  (3 emulated frames), because the old cap limited the game to ~8.5
  emulated fps even when the CPU was fast enough for more. Slices stay
  at 4,000 cycles and the 70 ms wall-clock budget still applies, so
  input stays responsive. The fps counter now counts emulated frames,
  not ticks with a completed frame.
- **Frame skipping (16 Dec 2026, on by default)** — render + 1-bit PNG
  is ~4.9 ms of the ~6.1 ms displayed frame, so displaying every frame
  is what makes games run in slow motion. Only every (skip+1)th
  emulated frame is now rendered/encoded/displayed; the core runs
  every frame, so game state, timing and joypad polling are unchanged
  (verified: displayed pictures, frame counts and cycle counts are
  identical with and without skipping — `tests/test_frameskip.py`).
  Measured emulated fps on PC (`tests/bench.py`, average of the four
  ROMs): skip 0: 163, skip 1: 279 (1.7×), skip 2: 370 (2.3×),
  skip 3: 433 (2.7×). The menu setting is **Auto** by default (fixed
  Off/1/2/3 are in the menu too, and the choice persists).
  **Auto retuned the same day (bug 13 below):** the first Auto chased
  real-time emulated fps and maxed the skip on slow games -- Super
  Mario Land read **7/1 fps at skip 3** on device. Auto now starts at
  skip 1, caps the skip by emulated-rate band (≤1 below 20 emulated
  fps, ≤2 below 35, tick-counted so it works with a frozen clock),
  drops straight to the cap when a game slows, and only raises the
  skip when the projected displayed rate stays ≥ ~5 fps. In the
  device-regime simulation in `tests/bench.py` that roughly doubles
  the displayed rate on slow games (synthetic LY-poll: 6.2/1.6 →
  6.0/3.0 emu/displayed fps; synthetic HALT: 9.6/2.4 → 9.0/4.5) for a
  small emulated-rate cost. Two caps
  rose to match: the per-tick cycle cap is now 421,344 (6 frames —
  real-time is 5.97 frames per 100 ms tick, so the old 3-frame cap
  made full speed unreachable) and the frozen-clock budget is one
  whole frame per tick (the old 20,000 cycles capped emulation at
  ~2.85 fps whenever the host clock didn't advance, and skipping
  cannot help there — it saves render time, not cycles). Button
  highlights invalidate immediately on press; the screen
  otherwise invalidates only on a new picture or the once-a-second
  status update (invalidating every tick spent e-ink refreshes
  redrawing the same picture), render happens at most once per tick
  (only the last displayed frame's picture is ever shown), and the
  full e-ink refresh now fires every 30 *displayed* frames, not
  emulated (at skip 3 that was every ~8 displayed frames). Honest
  expectation on the reader for a slow action game: emulated rate in
  the high single digits, displayed roughly half that with Auto --
  still slow motion, but no longer a 1 fps slideshow. The status line
  shows both rates, e.g. `7/3 fps` = 7 emulated, 3 displayed (per 10
  ticks, so per real second only if ticks keep their 100 ms pace).
- **Busy-wait + PNG costs (16 Dec 2026, bug 13 follow-up)** — a
  synthetic Super Mario Land-shaped ROM (`tests/synth_rom.py`: 40
  8x16 sprites, window status bar, scrolling, VRAM streaming; we do
  not have an SML ROM) shows why that game suffers most: busy-waiting
  on LY/STAT instead of HALTing makes the core ~2x the HALT version
  (5.7 vs 2.7 ms/frame PC), so frame skipping -- which only saves
  render+PNG -- buys much less. The 1-bit PNG is a fixed 3,092 bytes
  (stored, uncompressed) whatever the scene, so host decode does not
  grow with busy scenes. Core fast paths for the poll loop (merged
  `advance()` with no-boundary early-out, inlined interrupt check,
  LDH/CP/JR handlers, LY/STAT-first IO reads, WRAM DMA copy) cut
  synthetic LY-poll core ~17% and a 4-pixel chunk table cut 1-bit PNG
  encode ~43% (byte-identical output, verified against the old
  encoder on random frames).
- **Audio** — there is nothing to skip more efficiently: the core
  never simulated the APU. Writes to $FF10–$FF26 are ignored, reads
  return $FF (NR52 reads APU-on + all channels on), wave RAM is plain
  storage. An APU-write loop is the cheapest micro-benchmark in
  `tests/bench.py` (7.8M cycles/s on PC); the register behaviour is
  pinned by `tests/test_frameskip.py`.

The emulator advances in small cycle slices (4000 cycles each) on a
100 ms timer, with a ~70 ms wall-clock budget per tick (or a fixed
one-frame cycle budget if the host clock is frozen). A displayed frame
is rendered as soon as a slice completes its VBlank; skipped frames
are not rendered at all. On the ESP32-S3 the interpreted Lua
core runs several times slower than on this PC. The PC frame cost fell
2.1× (12.6 → 6.1 ms), so expect roughly **5–10 fps effective** on the
device without frame skipping, up from ~2–5 fps — still well short of
full speed (59.7 fps); with Auto frame skipping (default) lighter
games run closer to real speed, while slow busy-wait action games
stay in single-digit emulated fps with displayed roughly half that
(fixed Frame skip: Off/1 in the menu trades game speed for picture
rate). Turn-based games (2048,
GB-Wordyl, Pokémon-style) are the realistic fit; fast action games
will still feel sluggish. The status line on the play screen shows
`<emu>/<displayed> fps  f<frames> t<ticks>` so the actual device speed
can be read off it: frames climbing = emulation advancing; ticks
climbing with frames frozen = frames never completing; neither moving
= the tick itself not firing.

**The remaining ceiling.** The wall now is the interpreter itself: every
emulated instruction costs a Lua function dispatch plus the handler, and
the ESP32-S3 can only run on the order of a million simple Lua operations
a second. Full speed needs ~4.2M emulated cycles/s plus a render and a
PNG encode per frame — no amount of Lua-level optimisation reaches that
on this hardware. Getting to 59.7 fps would need the emulator to run as
native code, which stock XTOS does not allow for xtapps; that is the
custom-firmware route (CrossPoint and friends), not this app.

Optimisations in this build (measured on PC):
- PNG encoder: 4-pixel chunk table + deferred-modulo Adler-32 — 8-bit
  encode 13.7 ms → 9.8 ms per frame (−28%).
- 1-bit fallback encoder: ordered Bayer dithering instead of
  Floyd–Steinberg error diffusion — 11.0 ms → 5.2 ms per frame (−52%).
- Cycle-sliced ticks (see bug 7 below): a slow frame degrades gracefully
  to fewer frames rather than blocking input and redraws for seconds.
- All timers (fps, battery check, autosave, side-key dedupe) count
  ticks, not `ctx.clock:millis()` — see bug 8. Button minimum press
  duration counts emulated cycles instead — see bug 11.
- 10 Dec 2026 speed work (see the table above): HALT fast-forward,
  render rewrite + dirty flag, 1-bit PNG default, 3-frames-per-tick cap,
  inlined fetch and register access (kept; ~no effect on these ROMs).

## Real-ROM play-tests (on PC, Lua 5.5 via lupa)

`tests/playtest_roms.py` loads each open-source ROM below, runs 3,600
frames (~60 s emulated) with a scripted input sequence (Start, A/B,
D-pad), checks the screen keeps changing, and loads each ROM once through
the bundled `index.lua` UI mock. Licences and sources are in
`tests/roms/README.md`. Sample frames are in `tests/roms/shots/`.

Final run (8 Dec 2026, after all fixes below): **ALL PLAYTESTS PASSED**.
Re-run 9 Dec 2026 after the cycle-slicing change (bugs 7–9): still all
passed — the slicing path is covered by `test_gb.py` / `test_ui.py`, and
`playtest_roms.py` (whole-frame path) is unchanged by it.

| ROM | Result |
| --- | --- |
| 2048 (zlib) | Title → game board; D-pad moves merge tiles, score rises (verified in screenshots: tiles 2/4/8/16, score 000044). Battery save round-trips. |
| Tobu Tobu Girl (MIT) | Title screen renders; game runs, 50 distinct frames sampled. Battery save round-trips. |
| GB-Wordyl (GPL-3.0) | Title → gameplay; letter "E" placed on the grid, on-screen keyboard shown. 27 distinct frames. |
| Tuff (MIT) | Title → dungeon gameplay, player sprite visible in-room. MBC5+RAM+BATTERY save round-trips. |

Every ROM also loads through the UI path (list → tap → play screen →
frame produced). One harness gotcha worth knowing: lupa with
`encoding=None` passes Python `str` as userdata, which the core's button
table cannot index — the first play-test run silently pressed no buttons
at all. The harness now passes button names as `bytes`, as `test_gb.py`
does; the emulator itself was never at fault here (its Lua-side button
path always worked).

## Bugs found by the real-ROM play-tests (all fixed in this build)

1. **CB `RR r` crash** — the opcode-table builder's loop variable `rr`
   shadowed the rotate-right function `rr`, so `cbshift[4]` held a number
   and every CB 0x18–0x1F opcode crashed with "attempt to call a number
   value". Tobu Tobu Girl and GB-Wordyl hit this within seconds. Fixed by
   renaming the loop variable; regression test `CB RR A / RR C` added.
2. **STAT mode stuck with LCD off** — the PPU left a stale STAT mode behind
   when a game turned the LCD off, so 2048-gb spun forever polling STAT for
   mode 0 in its VRAM-copy loop and never drew a frame. Real hardware
   reports mode 0 with the LCD off; the PPU now does too. Regression test
   `STAT mode 0 with LCD off` added.
3. **Refresh tap dead on the device** — the list screen only accepted taps
   with `gesture == "tap"`, but the host often reports a plain tap-up with
   no gesture field (the Dictionary and Ink Home apps both accept
   nil-or-tap). Every list tap — Refresh and ROM rows — was dead. Now
   nil-or-tap counts as a tap.
4. **Stale list on reopen** — the host can suspend the app instead of
   unloading it, so reopening did not rerun `on_load` and the ROM list
   never rescanned. The app now rescans in `on_resume()` too.
5. **Second user folder ignored** — files copied to `AppFiles/gameboy/`
   (`ctx.files`) were never listed; only `XTApps/gameboy/files/`
   (`ctx.storage`) was checked. Both folders are now listed (the
   Dictionary app in the licorice-apps repo checks both).
6. **`.gbc` files hidden** — dual-mode `.gbc` games were filtered out
   entirely. They are now listed and run in DMG mode; CGB-only games are
   rejected with a clear message.

## Bugs found by the first real-device test (9 Dec 2026, all fixed)

Landa installed the rebuilt package and reported all three games he tried
stuck at their loading/title screens. The PC play-tests never saw this,
because they drive the core directly (`set_button`, `run_frame`) and the
mock clock always advances. On the device, three separate things conspired:

7. **Whole-frame ticks blocked the device** — `on_tick` ran up to 3 whole
   70224-cycle frames per tick, checking its 50 ms budget only *between*
   frames. In interpreted Lua on the ESP32-S3 one frame can take hundreds
   of ms, so a single tick blocked input processing and redraws for
   seconds; the game advanced imperceptibly and looked frozen. Fixed by
   slicing: `gb.run_cycles(4000)` per slice with a ~70 ms wall-clock
   budget per tick (fixed 20,000-cycle budget if the host clock is
   frozen), rendering as soon as a slice completes a VBlank. New core
   API: `gb.frame_ready()` (read-clears). Regression tests: sliced run
   reaches one/two frames with the right cycle counts in `test_gb.py`.
8. **Tap-up-only Start/A presses never reached the game** — the play
   screen only pressed buttons on pointer "down", but the host often
   reports a tap as a bare tap-up with no gesture and no preceding
   "down" (the same behaviour behind bug 3). Every game sat on its title
   screen waiting for Start. A tap on a control zone now makes a
   momentary (~2-tick) press; hold still works via down/move/up.
   Regression test: `tap-up Start reaches the game` in `test_ui.py`.
9. **Wall-clock timers silently died if `millis()` froze** — the side-key
   250 ms dedupe, swipe release, fps, battery check and autosave all used
   `ctx.clock:millis()`. If it doesn't advance on the device, each side
   key worked exactly once, swipe presses never released, fps stayed 0
   and autosaves never fired. All of them now count 100 ms ticks
   instead. Regression test: frozen-clock repeat key presses in
   `test_ui.py`. The play screen also now shows `f<frames> t<ticks>` in
   the status line, so a stuck game can be diagnosed on-device.

## Bugs found by the second real-device test (11 Dec 2026, all fixed)

Landa reported the speed-up build's loading screens loading (sometimes
faster) but the games not responding to button presses, and some games
looking almost inverted — and noted the buttons may never have worked,
the earlier builds being too slow to tell. He was right: three separate
bugs, all present from the start, all invisible to the old tests.

10. **JOYP selection bits swapped** — the core treated bit 5 low as
    "directions selected" and bit 4 low as "buttons selected"; real
    hardware is the opposite (P14/bit 4 = directions, P15/bit 5 =
    buttons, so games write 0x20 for directions and 0x10 for buttons).
    Every real game therefore saw scrambled controls: Start/A never
    appeared in the group it was polling. The tests missed it because
    the homebrew test ROM wrote the same swapped selection value as
    the core, and the play-tests injected inputs straight into the
    core and only checked that the screen kept changing (animations
    plus scrambled inputs still change the screen). Also fixed: both
    groups selected now reads as the AND of the two (it used to
    overflow into the selection bits), neither selected reads all-high
    (it used to read all-low), and the joypad interrupt fires on the
    correct group, including when a held button's group is selected.
11. **Presses shorter than one emulated frame** — a tap released after
    ~2 ticks, but a tick advances only ~20,000 cycles with a frozen
    host clock (a variable slice otherwise), so a tap could end well
    inside one 70,224-cycle frame, before the game's once-per-frame
    joypad poll ran. Every press now stays down for at least two
    emulated frames of cycles, whatever path it arrived by (tap-up,
    quick down+up, swipe, side key); a longer hold still releases on
    lift. The button highlight now tracks the core state, including
    that minimum-duration tail.
12. **PNG shades inverted** — GB shade 0 is the lightest and 3 the
    darkest, but the PNG encoder mapped shade 0 → black and 3 → white,
    inverting every frame in both the 8-bit and 1-bit encoders. The
    BGP/OBP palette registers themselves were always applied
    correctly; only the final shade→gray mapping was backwards, which
    is why palette fades/flashes still moved the right way, just
    inverted. The test pattern checks had codified the inversion
    (solid shade-3 row expected white).

Regression coverage for all three is `tests/test_input.py` (now run by
`build.sh`): JOYP unit checks with the real hardware selection values
for all eight buttons, both/neither-selected, and the interrupt;
palette checks (identity/inverted/fade BGP, OBP0/OBP1 sprites, 1-bit
vs 8-bit light/dark agreement); and end-to-end UI tests driving real
ROMs through host-style events at the real button coordinates — 2048
title → tap Start → board → swipe/tap moves tiles (frozen host clock),
Tuff title → quick A tap and side OK key → gameplay — plus
minimum-duration and highlight checks for every input path. Before the
fix that suite failed 49 checks, including both games not responding;
after it, all pass.

13. **Auto frame skip made Super Mario Land feel even slower (device,
    16 Dec 2026).** Status line read 7/1 fps (emulated/displayed),
    Auto settled at skip 3 (the cap). Diagnosis, reproduced with the
    synthetic ROMs in `tests/synth_rom.py` (no SML ROM available) and
    the device-regime simulation in `tests/bench.py`: (a) Auto's
    objective was wrong -- chasing 45-58 emulated fps, it maxed the
    skip on a game nowhere near target, collapsing displayed fps to
    ~1; the game logic ran faster but the picture updated so rarely
    it felt slower. (b) SML-shaped games are core-bound: busy-waiting
    on LY/STAT defeats HALT fast-forward (synthetic core 5.7 vs
    2.7 ms/frame HALT), and sprite/window/scroll scenes render ~50%
    dearer than the test ROMs, so skipping buys little. (c) Two host
    regressions amplified it: full e-ink refresh every 30 *emulated*
    frames (every ~8 displayed at skip 3) and invalidate/redraw every
    tick competing with displayed frames; encode also sits outside
    the 70 ms tick budget, so ticks overrun and the tick-counted fps
    overstates the real rate. Fixes: Auto retune (skip cap by
    emulated-rate band, displayed floor, start at skip 1), full
    refresh per 30 displayed frames, invalidate only on new
    picture/highlight/1 s status, render once per tick, core poll-loop
    fast paths, chunk-table 1-bit PNG. Simulation: synthetic LY-poll
    6.2/1.6 -> 6.0/3.0 fps, HALT 9.6/2.4 -> 9.0/4.5. Not yet
    device-verified; if Auto still feels wrong, fixed Frame skip: 1
    (or Off) is the setting to try, and the status-line fps pair +
    settled skip are the numbers that would settle it.

## Verified (on PC, Lua 5.5 via lupa)

- `tests/test_gb.py`: CPU unit checks (ADD/SUB/ADC/SBC flags, DAA, CB
  SET/BIT/SWAP/RR, 16-bit ADD, CALL/RET + stack, loops, LDH, RLCA), DMG boot
  register values, STAT-mode-0-with-LCD-off, 4 rendered frames of a homebrew
  test ROM (solid + checker rows verified pixel-for-pixel), rendered PNG
  decodes correctly (PIL), joypad A button reaches the game, save-state
  round-trip, MBC1 battery save/load round-trip. All pass.
- `tests/test_ui.py`: mocked-host smoke test of the bundled `index.lua` —
  ROM list, tap-to-load (including nil-gesture taps), `on_resume` rescan,
  tick loop producing a valid PNG frame, on-screen A button, physical keys,
  menu save/load state, change ROM, Exit button/menu row calling
  `ctx:quit()`, battery save on leave, split-ROM loading, `.gbc` listing,
  CGB-only rejection, `ctx.files` listing, tap-up-only Start press
  reaching the game and releasing, frozen-clock side-key repeats, sliced
  frame/tick counters in the status line. All pass.
- `tests/playtest_roms.py`: real open-source ROMs, see above. All pass.
- `tests/test_input.py`: JOYP/palette unit checks and end-to-end UI
  input tests on 2048 + Tuff, see bugs 10–12 above. All pass.
  Benchmark unchanged within noise (core+render+1-bit PNG ≈ 6.3 ms
  per displayed frame vs 6.10 ms before; the fixes are O(1) per
  press/read).
- `tests/test_frameskip.py` (16 Dec 2026): frame-skip equivalence
  (displayed pictures, frame and cycle counts identical at skip 0/1/3
  on 2048 + Tuff), display cadence and encode counts at fixed skip 2,
  Auto climbing to its cap when slow and falling to 0 when fast
  (including with a frozen host clock), menu cycling + persistence +
  relaunch restore, tap Start and immediate highlight with skipping
  on, and the APU register stub ($FF10–$FF26 read $FF / writes
  ignored, NR52, wave RAM storage). 48 checks, all pass.
- Package: manifest validates against the Licorice loader rules; container
  header is XTAP v1, feature mask 0x2; a fixed-DEK decrypt round-trip
  through the same HMAC/AES-CTR/XTCO path the firmware uses returns
  `index.lua` byte-identical to the source.
- `python3 /tmp/licorice-apps/tools/lualint55.py gameboy/index.lua`: no problems.

## Real-hardware status (first device test 9 Dec 2026)

- Install, launch and ROM listing work on the X4 Pro; three of Landa's
  own ROMs loaded but sat stuck at their loading/title screens (bugs
  7–9 above — whole-frame ticks, tap-up-only input, frozen-clock timers).
  Those are fixed in this build, which has **not yet been re-tested on
  the device**: please check the status line (`fps  f<frames> t<ticks>`)
  and report which ROMs, what the screen shows, and whether the counters
  move.
- Still untested on the device: the PNG-decode path (the firmware notes
  say PNG decode closed the app in all three tries with larger PNGs —
  this app's 160×144 PNG is much smaller, but it has not been decoded by
  a real reader yet; the 1-bit fallback exists if it fails); how the
  4 gray shades actually look on the e-ink panel; real-world frame rate;
  the hidden-menu unlock and install flow on the current firmware build
  (the packer's device key comes from XTOS build 26102301 — a future
  firmware build may rotate it, in which case the installer would report
  "Install failed" and the package would need repacking with the new key).
- Known approximation: the PPU renders once per VBlank from the state at that
  moment, so mid-frame scroll/window changes are not reproduced; STAT mode-1
  interrupts are not generated. Games that rely on raster effects may look
  off. No boot ROM is emulated (DMG post-boot register values are set
  directly); games that depend on the boot ROM will not work.

## Rebuild

`sh build.sh` — bundles, lints, runs the test suites (test_gb,
test_ui, test_input, test_frameskip), packs
`gameboy.xtapp`, and verifies the package. Needs the licorice-apps repo at
`/tmp/licorice-apps`, the verifier at `tools/verify_xtapp.py`, and a Python
with lupa, cryptography and pillow (`/tmp/luatest-venv` on this machine).
