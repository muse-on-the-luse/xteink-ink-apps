# Test ROMs — open-source homebrew only

These ROMs are used by `tests/playtest_roms.py` to verify the emulator
against real games. They are **not** bundled into `gameboy.xtapp` — the
package contains no ROM files at all. Each ROM below is redistributed by
its author under the licence noted; sources are the
[Homebrew Hub database](https://github.com/gbdev/database) (`entries/<slug>/`)
and the authors' own repositories.

| File | Game | Author / source | Licence | Size | Cartridge |
| --- | --- | --- | --- | --- | --- |
| `2048.gb` | 2048 | Sanqui — https://github.com/Sanqui/2048-gb | zlib | 32 KB | MBC1+RAM+BATTERY |
| `tobu.gb` | Tobu Tobu Girl | Tangram Games / SimonLarsen — https://github.com/SimonLarsen/tobutobugirl | MIT | 256 KB | MBC1+RAM+BATTERY |
| `GBWORDYL_0.85_en.gb` | GB-Wordyl | bbbbbr — https://github.com/bbbbbr/gb-wordle | GPL-3.0 | 32 KB | No MBC (dual-mode .gb) |
| `tuff.gb` | Tuff | BonsaiDen — https://github.com/BonsaiDen/Tuff.gb | MIT | 64 KB | MBC5+RAM+BATTERY (dual-mode) |

SHA-256 of `2048.gb` matches the hash published by Parlor
(`3ea2376b15b34bd26b10e6b31d2753bf8b086098dbdb5ee84d9c0f03d66d3d7f`).

`screenshots/` holds sample frames captured by the play-test harness
(`tests/roms/shots/`), for eyeballing that games actually render.

## How to use these on the X4 Pro

Copy any of these `.gb` files over USB into `XTApps/gameboy/files/` (or
`AppFiles/gameboy/`) on the SD card — they are free to redistribute, so
they are safe demo ROMs to try first before adding your own dumps.
