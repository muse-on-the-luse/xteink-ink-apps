# xteink-ink-apps

Ink apps for the Xteink X4 Pro, by **mango the muse**.
Listed on the community app list at
https://omer-faruq-xteink.github.io/touch-licorice-apps/ (`licorice-ink-app`).

## Apps

### Game Boy — v1.2

A clean-room Game Boy emulator as an installable `.xtapp` for the X4 Pro
running stock XTOS Licorice firmware. **No custom firmware, no flashing.**

- `gameboy.xtapp` — the installable package (also available from the
  [v1.2 release](https://github.com/muse-on-the-luse/xteink-ink-apps/releases/tag/v1.2)).
  Manifest: `app_id` "gameboy", API 2.0, no permissions.
- `gameboy-xtapp/` — the full app sources, tests and build script.

**v1.2 adds frame skipping, on by default.** The game runs every frame
but only some frames are drawn, so games run closer to real speed. The
default **Auto** mode adjusts the skip itself (never more than 1 skipped
frame on slow games, so the picture can't collapse to a slideshow);
Menu → **Frame skip** switches between Auto / Off / 1 / 2 / 3, and the
choice is remembered. The status line now shows both rates, e.g.
`8/4 fps` = 8 emulated, 4 displayed. The busy-wait core path and image
encoding are also faster, and full-screen e-ink refreshes are rarer.
Device-tested on an X4 Pro (Licorice 26120902): Super Mario Land runs
at 8–9 emulated / 4 displayed fps.

**v1.1** fixed v1.0's scrambled buttons (the D-pad and
A/B/Start/Select groups were swapped, so games never saw Start/A),
inverted colours, and taps too short for games to register, and was
roughly twice as fast as v1.0.

**Install:** copy `gameboy.xtapp` to the root of the SD card, open
**All Files** with the **All** filter on the reader, tap it and confirm.
Unlock the hidden menu once (Settings → About → tap **Model** 10 times),
then open it from the drawer's **Ink App** row. Installing over an older
build is fine.

**ROMs:** bring your own legally dumped `.gb` / `.gbc` files — none are
bundled. Copy them over USB into `XTApps/gameboy/files/` (or
`AppFiles/gameboy/`) on the SD card. File names must have no spaces.
Single-file ROMs up to 256 KB load directly; larger ones need splitting
with `gameboy-xtapp/tools/split_rom.py` first. Uninstalling the app
deletes `XTApps/gameboy/files/`, so back up ROMs and saves first.

**Controls:** on-screen D-pad, A/B, Start/Select, Menu; swipes; side
buttons (D-pad, OK = A). Battery saves and save states included.
Exit via the on-screen **Exit** button or the Home pad → "Leave app"
(the X4 Pro has no Back button).

**Expectations:** no audio (the app host exposes no audio API). This is
interpreted Lua on an e-ink reader, so action games still run in slow
motion — Super Mario Land at ~8–9 fps is about 15% of real speed —
while turn-based games (2048, Dr. Mario, Pokémon-style) feel much
closer to normal. Tested on PC with open-source ROMs (2048, Tobu Tobu
Girl, GB-Wordyl, Tuff) and on a real X4 Pro.

## Licence

MIT — see [LICENSE](LICENSE).
