#!/usr/bin/env python3
"""Split a large .gb ROM into 16 KB bank files + a .rominfo manifest for the xtapp.

The xtapp reads whole files only and the device heap is ~1 MB, so ROMs over
256 KB cannot be loaded as one file. This tool cuts them into bank files the
app loads on demand:

  python3 split_rom.py game.gb [out_dir]

Writes <base>.b000 ... <base>.bNNN and <base>.rominfo (JSON with title, type,
rom_size, ram_size, banks) into out_dir (default: current directory). Copy the
files into XTApps/gameboy/files/ on the SD card next to the app.
No ROM data is included in the tool itself; it only processes a file you give it.
"""
import json
import os
import sys


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    src = sys.argv[1]
    out_dir = sys.argv[2] if len(sys.argv) > 2 else "."
    data = open(src, "rb").read()
    if len(data) % 16384 != 0:
        print(f"warning: ROM size {len(data)} is not a multiple of 16 KB; padding with zeros")
        data = data + b"\x00" * (16384 - len(data) % 16384)
    base = os.path.splitext(os.path.basename(src))[0]
    base = "".join(c if c.isalnum() or c in "._-" else "_" for c in base)
    title = data[0x134:0x144].rstrip(b"\x00").decode("ascii", "replace").strip() or base
    nbanks = len(data) // 16384
    os.makedirs(out_dir, exist_ok=True)
    for i in range(nbanks):
        with open(os.path.join(out_dir, f"{base}.b{i:03d}"), "wb") as f:
            f.write(data[i * 16384:(i + 1) * 16384])
    info = {"title": title, "type": data[0x147], "rom_size": data[0x148],
            "ram_size": data[0x149], "banks": nbanks, "cgb": data[0x143]}
    with open(os.path.join(out_dir, base + ".rominfo"), "w", encoding="utf-8") as f:
        json.dump(info, f)
    print(f"{base}: {nbanks} banks, {len(data)} bytes -> {out_dir}")
    print(f"  title={title!r} type=0x{info['type']:02X} rom_size=0x{info['rom_size']:02X} "
          f"ram_size=0x{info['ram_size']:02X}")


if __name__ == "__main__":
    main()
