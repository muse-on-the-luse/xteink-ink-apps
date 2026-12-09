#!/usr/bin/env python3
"""Verify the built gameboy.xtapp (replaces the lost /tmp/verify_xtapp2.py).

Checks, without needing the device private key:
  1. The package parses as a Licorice container (XTAP v1, 0x80 header,
     total size, feature mask 0x2, code section in bounds and <= 512 KB).
  2. The packaged manifest validates against the Licorice loader rules
     (xtpack.validate_manifest) and carries format version "1.0".
  3. The packaged code section is exactly the XTCO of the current
     gameboy/index.lua (same length as a fresh build_xtco of it).
  4. Fixed-DEK round-trip: rebuild a container from the same manifest +
     index.lua with a known DEK/IV, decrypt it through the firmware's own
     HMAC/AES-CTR/XTCO path (read_licorice_code), and confirm the entry
     comes back byte-identical to gameboy/index.lua. This proves the
     crypto path the firmware uses; the real package's DEK stays wrapped
     for the device key and cannot be unwrapped on this machine.

Run from the gameboy-xtapp directory:
  /tmp/luatest-venv/bin/python tools/verify_xtapp.py
Needs the licorice-apps repo at /tmp/licorice-apps (or $LICORICE_APPS).
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LICORICE_APPS = os.environ.get("LICORICE_APPS", "/tmp/licorice-apps")
sys.path.insert(0, LICORICE_APPS)
sys.path.insert(0, os.path.join(LICORICE_APPS, "tools", "vendor"))
import xtapp  # noqa: E402
import xtpack  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  -- {detail}"))
    if not cond:
        FAILURES.append(name)


def main():
    pkg_path = os.path.join(HERE, "gameboy.xtapp")
    index_path = os.path.join(HERE, "gameboy", "index.lua")
    manifest_path = os.path.join(HERE, "gameboy", "manifest.json")
    pkg = open(pkg_path, "rb").read()
    index = open(index_path, "rb").read()
    manifest = json.load(open(manifest_path, encoding="utf-8"))

    # 1. Container structure.
    head, obj = xtapp.read_licorice_container(pkg, pkg_path)
    check("header is XTAP v1, 0x80", head["version"] == 1 and head["header_size"] == 0x80,
          str(head))
    check("total size matches file", head["total_size"] == len(pkg),
          f"header {head['total_size']} vs file {len(pkg)}")
    check("feature mask has code bit (0x2)", head["feature_mask"] & 0x02 == 0x02,
          f"mask 0x{head['feature_mask']:x}")
    check("DEK wrap fields present", head["has_dek_wrap"])
    secs = xtapp.licorice_sections(pkg)
    code_off, code_len = secs["code"]
    check("code section in bounds", 0 < code_off and code_off + code_len <= len(pkg),
          f"off {code_off} len {code_len} file {len(pkg)}")
    check("code section <= 512 KB", code_len <= xtapp.LICORICE_INMEM_MAX,
          f"{code_len} bytes")
    print(f"  package: {len(pkg)} bytes, code section {code_len} bytes")

    # 2. Packaged manifest validates; format version must be "1.0".
    try:
        xtpack.validate_manifest(obj, "packaged manifest")
        check("packaged manifest validates", True)
    except SystemExit as e:
        check("packaged manifest validates", False, str(e))
    check("manifest version is format version 1.0", obj.get("version") == "1.0",
          f"got {obj.get('version')!r}")
    check("manifest app_id is gameboy", obj.get("app_id") == "gameboy",
          f"got {obj.get('app_id')!r}")
    check("manifest matches source manifest", obj.get("app_id") == manifest.get("app_id")
          and obj.get("display_name") == manifest.get("display_name"))

    # 3. Code section is the XTCO of the current index.lua.
    plain = xtapp.build_xtco([("index.lua", index)])
    check("code section length matches XTCO(index.lua)", code_len == len(plain),
          f"package {code_len} vs XTCO {len(plain)}")

    # 4. Fixed-DEK decrypt round-trip through the firmware's own path.
    dek = b"GameBoyVerify!42"  # 16-byte fixed DEK, test only
    iv = b"\x00" * 16
    test_pkg, used_dek = xtapp.build_licorice_container(
        manifest, bytes.fromhex(xtpack.DEVICE_PUBKEY_HEX),
        dek=dek, code_files=[("index.lua", index)], iv=iv)
    check("round-trip uses the fixed DEK", used_dek == dek)
    files = xtapp.read_licorice_code(test_pkg, dek)
    got = dict(files).get("index.lua")
    check("decrypt round-trip returns index.lua byte-identical", got == index,
          f"got {None if got is None else len(got)} bytes, want {len(index)}")

    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILURES: {FAILURES}")
        sys.exit(1)
    print("PACKAGE VERIFIED")


if __name__ == "__main__":
    main()
