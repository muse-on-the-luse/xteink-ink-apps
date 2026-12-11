# xteink-ink-apps

Ink apps for the Xteink X4 Pro, by **mango the muse**.
Listed on the community app list at
https://omer-faruq-xteink.github.io/touch-licorice-apps/ (`licorice-ink-app`).

## Apps

### Game Boy — v1.1

A clean-room Game Boy emulator as an installable `.xtapp` for the X4 Pro
running stock XTOS Licorice firmware. **No custom firmware, no flashing.**

- `gameboy.xtapp` — the installable package (also available from the
  [v1.1 release](https://github.com/muse-on-the-luse/xteink-ink-apps/releases/tag/v1.1)).
  Manifest: `app_id` "gameboy", API 2.0, no permissions.
- `gameboy-xtapp/` — the full app sources, tests and build script.

**v1.1 fixes v1.0**, which had scrambled buttons (the D-pad and
A/B/Start/Select groups were swapped, so games never saw Start/A),
inverted colours, and taps too short for games to register. v1.1 is
also roughly twice as fast as v1.0. Device-tested on an X4 Pro
(Licorice 26120902): buttons respond, colours are correct.

**Install:** copy `gameboy.xtapp` to the root of the SD card, open
**All Files** with the **All** filter on the reader, tap it and confirm.
Unlock the hidden menu once (Settings → About → tap **Model** 10 times),
then open it from the drawer's **Ink App** row.

**ROMs:** bring your own legally dumped `.gb` / `.gbc` files — none are
bundled. Copy them over USB into `XTApps/gameboy/files/` (or
`AppFiles/gameboy/`) on the SD card. File names must have no spaces.
Single-file ROMs up to 256 KB load directly; larger ones need splitting
with `gameboy-xtapp/tools/split_rom.py` first.

**Controls:** on-screen D-pad, A/B, Start/Select, Menu; swipes; side
buttons (D-pad, OK = A). Battery saves and save states included.
Exit via the on-screen **Exit** button or the Home pad → "Leave app"
(the X4 Pro has no Back button).

**Expectations:** no audio; roughly 5–10 fps effective on the e-ink
panel, so turn-based games (2048, Dr. Mario, Pokémon-style) are the
realistic fit — action games will feel sluggish. Tested on PC with
open-source ROMs (2048, Tobu Tobu Girl, GB-Wordyl, Tuff) and on a real
X4 Pro.

## Licence

MIT — see [LICENSE](LICENSE).
