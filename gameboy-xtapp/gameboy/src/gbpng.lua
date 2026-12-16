-- gbpng.lua -- minimal grayscale PNG encoder (Lua 5.5, 32-bit-int safe).
--
-- Encodes a 160x144 framebuffer (values 0..3) as an 8-bit grayscale PNG
-- with uncompressed (stored) zlib blocks. The host decodes PNGs with
-- ctx.image:decode; a PNG is the only way to paint 23,040 pixels in one
-- draw command (the host caps a redraw at ~1024 commands).
--
-- CRC32 is computed with 16-bit halves so no value exceeds 2^31.
-- Shades: the framebuffer holds GB shades, 0 = lightest .. 3 = darkest
-- (after BGP/OBP mapping), while PNG gray is brightness, 0 = black ..
-- 255 = white. So shade 0 -> 255, 1 -> 170, 2 -> 85, 3 -> 0. This was
-- originally the other way round, which inverted every frame in both
-- the 8-bit and the 1-bit encoder (dark text on light ground came out
-- as light text on dark). The 1-bit encoder thresholds the same GRAY
-- table, and PNG 1-bit grayscale is 0 = black, 1 = white, so fixing
-- the table fixes both polarities at once.

local PNG = {}

local GRAY = { 255, 170, 85, 0 }

-- CRC32 table, stored as hi/lo 16-bit halves (polynomial 0xEDB88320).
local CRC_HI, CRC_LO = {}, {}
do
  for n = 0, 255 do
    local hi, lo = 0, n
    for _ = 1, 8 do
      local bit = lo & 1
      -- c >> 1 on the 32-bit value (hi, lo):
      local nhi = hi >> 1
      local nlo = (lo >> 1) | ((hi & 1) << 15)
      hi, lo = nhi, nlo
      if bit ~= 0 then
        hi = hi ~ 0xEDB8
        lo = lo ~ 0x8320
      end
    end
    CRC_HI[n + 1] = hi
    CRC_LO[n + 1] = lo
  end
end

local function crc32(data, crc_hi, crc_lo)
  -- Start value 0xFFFFFFFF (hi/lo 0xFFFF); final xor applied on return.
  crc_hi = crc_hi or 0xFFFF
  crc_lo = crc_lo or 0xFFFF
  for i = 1, #data do
    local b = string.byte(data, i)
    local idx = ((crc_lo & 0xFF) ~ b) + 1
    -- crc >> 8, then xor with the table entry:
    local nhi = crc_hi >> 8
    local nlo = ((crc_hi & 0xFF) << 8) | (crc_lo >> 8)
    crc_hi = nhi ~ CRC_HI[idx]
    crc_lo = nlo ~ CRC_LO[idx]
  end
  return crc_hi ~ 0xFFFF, crc_lo ~ 0xFFFF
end

local function be32(v)
  return string.char((v >> 24) & 0xFF, (v >> 16) & 0xFF, (v >> 8) & 0xFF, v & 0xFF)
end

local function chunk(kind, data)
  local hi, lo = crc32(kind .. data)
  return be32(#data) .. kind .. data .. be32(hi * 65536 + lo)
end

local function adler32(data)
  -- Deferred modulo (NMAX 5552): a stays < ~1.5M and b < ~8.2e9, which
  -- fits Lua 5.5's 64-bit integers; the per-byte % was the hot loop.
  local a, b = 1, 0
  local n = #data
  local i = 1
  while i <= n do
    local chunk_end = math.min(i + 5551, n)
    while i <= chunk_end do
      a = a + string.byte(data, i)
      b = b + a
      i = i + 1
    end
    a = a % 65521
    b = b % 65521
  end
  return b * 65536 + a
end

-- 4-pixel chunk table: one lookup + one 4-byte string per 4 pixels,
-- instead of a string.char call per pixel. Index = v0*64+v1*16+v2*4+v3.
local CHUNK4 = {}
do
  for v = 0, 255 do
    CHUNK4[v + 1] = string.char(GRAY[((v >> 6) & 3) + 1], GRAY[((v >> 4) & 3) + 1],
      GRAY[((v >> 2) & 3) + 1], GRAY[(v & 3) + 1])
  end
end

-- Encode fb (table 1..23040 of 0..3) at 160x144. Returns the PNG bytes.
function PNG.encode(fb, w, h)
  w = w or 160
  h = h or 144
  -- Raw scanlines: filter byte 0 + one gray byte per pixel, built
  -- 4 pixels at a time from CHUNK4 (w is a multiple of 4 for 160x144;
  -- any remainder falls back to one byte at a time).
  local rows = {}
  for y = 0, h - 1 do
    local row = { string.char(0) }
    local base = y * w
    local x = 1
    while x + 3 <= w do
      local idx = (fb[base + x] or 0) * 64 + (fb[base + x + 1] or 0) * 16 +
        (fb[base + x + 2] or 0) * 4 + (fb[base + x + 3] or 0)
      row[#row + 1] = CHUNK4[idx + 1]
      x = x + 4
    end
    while x <= w do
      row[#row + 1] = string.char(GRAY[(fb[base + x] or 0) + 1])
      x = x + 1
    end
    rows[y + 1] = table.concat(row)
  end
  local raw = table.concat(rows)
  -- zlib stream with stored blocks (max 65535 bytes each).
  local zb = { string.char(0x78, 0x01) }
  local pos = 1
  while pos <= #raw do
    local n = #raw - pos + 1
    if n > 65535 then n = 65535 end
    local last = (pos + n - 1 >= #raw) and 1 or 0
    zb[#zb + 1] = string.char(last, n & 0xFF, (n >> 8) & 0xFF,
      (~n) & 0xFF, ((~n) >> 8) & 0xFF)
    zb[#zb + 1] = raw:sub(pos, pos + n - 1)
    pos = pos + n
  end
  zb[#zb + 1] = be32(adler32(raw))
  local zdata = table.concat(zb)
  local ihdr = be32(w) .. be32(h) .. string.char(8, 0, 0, 0, 0)
  return "\137PNG\r\n\26\n" .. chunk("IHDR", ihdr) .. chunk("IDAT", zdata) .. chunk("IEND", "")
end

-- Encode fb as a 1-bit grayscale PNG with ordered (Bayer 4x4) dithering.
-- Fallback if the host refuses the 8-bit PNG: same chunk/CRC helpers,
-- bit-packed rows (MSB first), colour type 0, bit depth 1.
-- Ordered dithering replaces the old Floyd-Steinberg error diffusion: it
-- is a single threshold test per pixel (no error buffers, no per-pixel
-- arithmetic on neighbours) and renders the four shades as stable
-- patterns, which suits an e-ink panel.
local BAYER = { 0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5 }
-- 4-pixel chunk table for the 1-bit encoder: NIBBLE[yphase][idx] is the
-- 4 output bits for pixels with shades packed idx = v0*64+v1*16+v2*4+v3
-- (same packing as CHUNK4). Chunks start at x = 1, 5, 9, ... so the
-- Bayer x-phase within a chunk is always 0,1,2,3 and only the y-phase
-- (y & 3) varies -- 4 tables of 256 nibbles replace 4 threshold tests
-- and 8 table lookups per 4 pixels. Two nibbles make one packed byte.
local NIBBLE = {}
do
  for yphase = 0, 3 do
    local by = yphase * 4
    local tab = {}
    for v = 0, 255 do
      local bits = 0
      for k = 0, 3 do
        local shade = (v >> (6 - k * 2)) & 3
        local gray = GRAY[shade + 1]
        local t = (BAYER[by + k + 1] + 1) * 16 - 8
        if gray >= t then bits = bits | (0x8 >> k) end
      end
      tab[v + 1] = bits
    end
    NIBBLE[yphase + 1] = tab
  end
end
function PNG.encode1bit(fb, w, h)
  w = w or 160
  h = h or 144
  local rows = {}
  for y = 0, h - 1 do
    local base = y * w
    local by = (y & 3) * 4
    local nib = NIBBLE[(y & 3) + 1]
    -- Pack bits MSB first, 8 pixels at a time (two 4-pixel chunks).
    -- w is a multiple of 8 for 160x144; the tail loop covers other
    -- widths pixel by pixel.
    local row = { string.char(0) }
    local x = 1
    while x + 7 <= w do
      local i1 = (fb[base + x] or 0) * 64 + (fb[base + x + 1] or 0) * 16 +
        (fb[base + x + 2] or 0) * 4 + (fb[base + x + 3] or 0)
      local i2 = (fb[base + x + 4] or 0) * 64 + (fb[base + x + 5] or 0) * 16 +
        (fb[base + x + 6] or 0) * 4 + (fb[base + x + 7] or 0)
      row[#row + 1] = string.char(nib[i1 + 1] * 16 + nib[i2 + 1])
      x = x + 8
    end
    while x <= w do
      local b = 0
      for k = 0, 7 do
        local px = x + k
        if px <= w then
          local v = GRAY[(fb[base + px] or 0) + 1]
          local t = (BAYER[by + ((px - 1) & 3) + 1] + 1) * 16 - 8
          if v >= t then b = b | (0x80 >> k) end
        end
      end
      row[#row + 1] = string.char(b)
      x = x + 8
    end
    rows[y + 1] = table.concat(row)
  end
  local raw = table.concat(rows)
  local zb = { string.char(0x78, 0x01) }
  local pos = 1
  while pos <= #raw do
    local n = #raw - pos + 1
    if n > 65535 then n = 65535 end
    local last = (pos + n - 1 >= #raw) and 1 or 0
    zb[#zb + 1] = string.char(last, n & 0xFF, (n >> 8) & 0xFF,
      (~n) & 0xFF, ((~n) >> 8) & 0xFF)
    zb[#zb + 1] = raw:sub(pos, pos + n - 1)
    pos = pos + n
  end
  zb[#zb + 1] = be32(adler32(raw))
  local zdata = table.concat(zb)
  local ihdr = be32(w) .. be32(h) .. string.char(1, 0, 0, 0, 0)
  return "\137PNG\r\n\26\n" .. chunk("IHDR", ihdr) .. chunk("IDAT", zdata) .. chunk("IEND", "")
end

return PNG
