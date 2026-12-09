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
  (`test_ui.py`), real-ROM play-tests (`playtest_roms.py`), and the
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
- **Side buttons:** up / down / left / right = D-pad, OK = A. (The side
  buttons send duplicate events; the app dedupes them.)
- **Menu:** Resume, Save state, Load state, Save battery, Reset game,
  Change ROM, Exit app. The game pauses while the menu is open.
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
- Display: 160×144 rendered at 4 shades, scaled 3× to 480×432. The frame is
  encoded as a small grayscale PNG and decoded by the host (one draw call —
  per-pixel drawing is not possible on this host). A dithered 1-bit PNG is
  used automatically if the 8-bit PNG fails to decode.
- Speed: see "Performance" below. Turn-based games (2048, GB-Wordyl,
  Pokémon-style) are the realistic fit; fast action games will feel sluggish.
  A full e-ink refresh runs every 30 frames to clear ghosting.
- **No audio** — the xtapp host exposes no audio API; APU registers accept
  writes and read back 0xFF.

## Performance (measured on PC, Lua 5.5 via lupa)

Per-frame costs on this PC, averaged over 3,600 emulated frames per ROM
(`tests/playtest_roms.py`, final run 8 Dec 2026):

| ROM | CPU + timing | PPU render | PNG encode | Core + render |
| --- | --- | --- | --- | --- |
| 2048 | 6.3 ms | 5.2 ms | 6.9 ms | 11.5 ms |
| Tobu Tobu Girl | 7.4 ms | 5.8 ms | 7.6 ms | 13.2 ms |
| GB-Wordyl | 6.2 ms | 5.7 ms | 7.0 ms | 11.9 ms |
| Tuff | 7.6 ms | 5.8 ms | 8.3 ms | 13.3 ms |

The emulator runs a full Game Boy frame per tick on a 100 ms timer (up to
3 frames per tick if budget allows, capped at 50 ms of emulation per tick).
On the ESP32-S3 the interpreted Lua core runs several times slower than on
this PC, so expect roughly **4–8 fps effective** on the device — the
100 ms tick is the floor, and the e-ink panel cannot show more anyway.

Optimisations in this build (measured on PC):
- PNG encoder: 4-pixel chunk table + deferred-modulo Adler-32 — 8-bit
  encode 13.7 ms → 9.8 ms per frame (−28%).
- 1-bit fallback encoder: ordered Bayer dithering instead of
  Floyd–Steinberg error diffusion — 11.0 ms → 5.2 ms per frame (−52%).
- The tick loop already budgets 50 ms of emulation per 100 ms tick, so a
  slow frame degrades gracefully to fewer frames rather than stalling input.

## Real-ROM play-tests (on PC, Lua 5.5 via lupa)

`tests/playtest_roms.py` loads each open-source ROM below, runs 3,600
frames (~60 s emulated) with a scripted input sequence (Start, A/B,
D-pad), checks the screen keeps changing, and loads each ROM once through
the bundled `index.lua` UI mock. Licences and sources are in
`tests/roms/README.md`. Sample frames are in `tests/roms/shots/`.

Final run (8 Dec 2026, after all fixes below): **ALL PLAYTESTS PASSED**.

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
  CGB-only rejection, `ctx.files` listing. All pass.
- `tests/playtest_roms.py`: real open-source ROMs, see above. All pass.
- Package: manifest validates against the Licorice loader rules; container
  header is XTAP v1, feature mask 0x2; a fixed-DEK decrypt round-trip
  through the same HMAC/AES-CTR/XTCO path the firmware uses returns
  `index.lua` byte-identical to the source.
- `python3 /tmp/licorice-apps/tools/lualint55.py gameboy/index.lua`: no problems.

## Not yet tested on real hardware

- Installing and launching on the X4 Pro; the PNG-decode path on the device
  (the firmware notes say PNG decode closed the app in all three tries with
  larger PNGs — this app's 160×144 PNG is much smaller, but it has not been
  decoded by a real reader yet; the 1-bit fallback exists if it fails);
  how the 4 gray shades actually look on the e-ink panel; real-world frame
  rate; the hidden-menu unlock and install flow on the current firmware
  build (the packer's device key comes from XTOS build 26102301 — a future
  firmware build may rotate it, in which case the installer would report
  "Install failed" and the package would need repacking with the new key).
- Known approximation: the PPU renders once per VBlank from the state at that
  moment, so mid-frame scroll/window changes are not reproduced; STAT mode-1
  interrupts are not generated. Games that rely on raster effects may look
  off. No boot ROM is emulated (DMG post-boot register values are set
  directly); games that depend on the boot ROM will not work.

## Rebuild

`sh build.sh` — bundles, lints, runs all three test suites, packs
`gameboy.xtapp`, and verifies the package. Needs the licorice-apps repo at
`/tmp/licorice-apps`, the verifier at `tools/verify_xtapp.py`, and a Python
with lupa, cryptography and pillow (`/tmp/luatest-venv` on this machine).
