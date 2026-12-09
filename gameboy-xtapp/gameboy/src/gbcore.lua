-- gbcore.lua -- clean-room Game Boy (DMG) emulator core, Lua 5.5.
--
-- Written from the public Game Boy hardware architecture (LR35902 CPU, PPU,
-- MBC1/2/3/5) for the Xteink X4 Pro xtapp. No emulator source was copied.
-- 32-bit-integer safe: all arithmetic stays below 2^31 (masks use 0x7fffffff
-- and smaller); no literal above 2^31-1 appears.
--
-- The core is deliberately frame-based for the PPU (rendered once per
-- VBlank) and slice-based for the CPU, so the host can run it from on_tick.
-- Sound is not emulated (the host has no audio API); APU registers accept
-- writes and read back 0xFF.
--
-- Usage:
--   local GB = <this file's return value>
--   local gb = GB.new(loader)   -- loader: { banks=n, bank=function(i)->16KB string,
--                                 --           ram_banks=..., battery=bool, title=string }
--   gb:run_frame()              -- run one 70224-cycle frame; gb.frame_ready when drawn
--   gb:render()                 -- (re)build gb.fb (160*144 values 0..3)
--   gb:set_button('a', true)    -- 'right','left','up','down','a','b','select','start'
--   gb:save_battery() -> string|nil ; gb:load_battery(s)
--   gb:save_state() -> string ; gb:load_state(s) -> true|nil,err

local GB = {}

-- Cartridge type byte (0x147) -> { mbc=, battery= }
local CART = {
  [0x00] = { mbc = 0, battery = false },
  [0x01] = { mbc = 1, battery = false },
  [0x02] = { mbc = 1, battery = false },
  [0x03] = { mbc = 1, battery = true },
  [0x05] = { mbc = 2, battery = false },
  [0x06] = { mbc = 2, battery = true },
  [0x08] = { mbc = 0, battery = true },
  [0x09] = { mbc = 0, battery = true },
  [0x0F] = { mbc = 3, battery = true },
  [0x10] = { mbc = 3, battery = true },
  [0x11] = { mbc = 3, battery = false },
  [0x12] = { mbc = 3, battery = false },
  [0x13] = { mbc = 3, battery = true },
  [0x19] = { mbc = 5, battery = false },
  [0x1A] = { mbc = 5, battery = false },
  [0x1B] = { mbc = 5, battery = true },
  [0x1C] = { mbc = 5, battery = false },
  [0x1D] = { mbc = 5, battery = false },
  [0x1E] = { mbc = 5, battery = true },
}

-- RAM size byte (0x149) -> bytes
local RAM_SIZES = { [0] = 0, [1] = 2048, [2] = 8192, [3] = 32768, [4] = 131072, [5] = 65536 }
local ROM_SIZES = { -- header ROM-size code -> total ROM size in KB
  [0] = 32, [1] = 64, [2] = 128, [3] = 256, [4] = 512, [5] = 1024,
  [6] = 2048, [7] = 4096, [8] = 8192, [0x52] = 1152, [0x53] = 1280, [0x54] = 1536 }

-- ROM size byte (0x148) -> number of 16KB banks
local function rom_banks_for(sz)
  if sz <= 8 then return 2 << sz end -- 2,4,8,16,32,64,128,256,512 banks
  if sz == 0x52 then return 72 end
  if sz == 0x53 then return 80 end
  if sz == 0x54 then return 96 end
  return 2
end

function GB.new(loader, header)
  local h = header or {}
  local cart = CART[h.type or 0] or { mbc = 0, battery = false }
  local mbc = cart.mbc
  local ram_size = RAM_SIZES[h.ram_size or 0] or 0
  if mbc == 2 then ram_size = 512 end
  -- Bank count from the header ROM-size code (ROM_SIZES is KB).
  local nbanks = (ROM_SIZES[h.rom_size or 0] or 32) // 16
  if nbanks < 2 then nbanks = 2 end
  if nbanks > 512 then nbanks = 512 end

  -- CPU registers (DMG post-boot values; PC starts at 0x0100, no boot ROM).
  local A, F, B, C, D, E, H, L = 0x01, 0xB0, 0x00, 0x13, 0x00, 0xD8, 0x01, 0x4D
  local SP, PC = 0xFFFE, 0x0100
  local IME, halted = false, false
  local ei_delay = 0 -- EI takes effect after the next instruction

  -- Memory regions (0-based Lua tables).
  local vram, wram, oam, hram = {}, {}, {}, {}
  for i = 0, 8191 do vram[i] = 0; wram[i] = 0 end
  for i = 0, 159 do oam[i] = 0 end
  for i = 0, 127 do hram[i] = 0 end
  local io = {} -- 0xFF00..0xFF7F, sparse; defaults handled on read
  for i = 0, 0x7F do io[i] = 0 end
  io[0x40] = 0x91 -- LCDC on, BG on (matches post-boot state)
  io[0x41] = 0x85
  io[0x47] = 0xFC -- BGP
  io[0x48] = 0xFF -- OBP0
  io[0x49] = 0xFF -- OBP1
  local eram = {}
  for i = 0, ram_size - 1 do eram[i] = 0 end
  local eram_dirty = false

  -- Interrupts
  local IE, IF = 0, 0

  -- MBC state
  local rom_bank, ram_bank = 1, 0
  local ram_enable, mbc1_mode = false, 0
  local mbc1_hi = 0 -- MBC1 upper ROM bits
  local rtc_sel, rtc_latch = 0, 0
  local rtc = { 0, 0, 0, 0, 0 } -- seconds, minutes, hours, days lo, days hi (stub)

  -- Timer state
  local div16, tima, tma, tac = 0xABCC, 0, 0, 0
  local div_acc, tima_acc = 0, 0

  -- PPU state
  local ly, line_cyc, stat_mode = 0, 0, 2
  local frame_count = 0
  local cycles_total = 0

  -- Joypad: bits 0..7 = right left up down a b select start; 1 = pressed
  local joy = 0
  local joy_sel = 0x30

  -- Framebuffer: 160*144 values 0..3, index y*160+x+1
  local fb = {}
  for i = 1, 160 * 144 do fb[i] = 0 end

  -- ROM bank cache (bank number -> 16KB string), max 6 entries
  local bankcache, bankorder = {}, {}

  local function get_bank(n)
    local s = bankcache[n]
    if s then return s end
    s = loader.bank(n)
    if not s then return nil end
    bankcache[n] = s
    bankorder[#bankorder + 1] = n
    if #bankorder > 6 then
      local old = bankorder[1]
      table.remove(bankorder, 1)
      bankcache[old] = nil
    end
    return s
  end

  local eff_rom_bank -- forward declaration (defined below, after mbc_write)

  local function rom_byte(a) -- a in 0..0x7FFF
    local bank = 0
    local off = a
    if a >= 0x4000 then
      bank = eff_rom_bank()
      off = a - 0x4000
    end
    if bank >= nbanks then bank = bank % nbanks end
    local s = get_bank(bank)
    if not s then return 0xFF end
    return string.byte(s, off + 1) or 0xFF
  end

  -- Forward declarations (rd/wr used by opcode handlers defined below)
  local rd, wr

  local function read_joypad()
    local v = 0xC0 + joy_sel
    if (joy_sel & 0x20) == 0 then -- directions selected (bit5 low)
      local d = 0x0F
      if (joy & 0x01) ~= 0 then d = d - 0x01 end -- right
      if (joy & 0x02) ~= 0 then d = d - 0x02 end -- left
      if (joy & 0x04) ~= 0 then d = d - 0x04 end -- up
      if (joy & 0x08) ~= 0 then d = d - 0x08 end -- down
      v = v + d
    end
    if (joy_sel & 0x10) == 0 then -- buttons selected (bit4 low)
      local b = 0x0F
      if (joy & 0x10) ~= 0 then b = b - 0x01 end -- A
      if (joy & 0x20) ~= 0 then b = b - 0x02 end -- B
      if (joy & 0x40) ~= 0 then b = b - 0x04 end -- Select
      if (joy & 0x80) ~= 0 then b = b - 0x08 end -- Start
      v = v + b
    end
    return v & 0xFF
  end

  rd = function(a)
    if a < 0x8000 then return rom_byte(a) end
    if a < 0xA000 then return vram[a - 0x8000] end
    if a < 0xC000 then
      if mbc == 2 then
        if not ram_enable then return 0xFF end
        return (eram[a - 0xA000] or 0) & 0x0F
      end
      if not ram_enable or ram_size == 0 then return 0xFF end
      local off = a - 0xA000
      if ram_size <= 8192 then return eram[off] or 0 end
      return eram[ram_bank * 8192 + off] or 0
    end
    if a < 0xE000 then return wram[a - 0xC000] end
    if a < 0xFE00 then return wram[a - 0xE000] end -- echo RAM
    if a < 0xFEA0 then return oam[a - 0xFE00] end
    if a < 0xFF00 then return 0xFF end
    if a < 0xFF80 then
      local r = a - 0xFF00
      if r == 0x00 then return read_joypad() end
      if r == 0x04 then return (div16 >> 8) & 0xFF end
      if r == 0x05 then return tima end
      if r == 0x06 then return tma end
      if r == 0x07 then return tac end
      if r == 0x0F then return IF | 0xE0 end
      if r == 0x44 then return ly end
      if r >= 0x10 and r <= 0x26 then return 0xFF end -- APU: no sound
      return io[r] or 0
    end
    if a < 0xFFFF then return hram[a - 0xFF80] end
    return IE
  end

  local function do_dma(src)
    src = src & 0xFF
    local base = src * 0x100
    for i = 0, 159 do oam[i] = rd(base + i) end
  end

  local function mbc_write(a, v)
    if mbc == 0 then return end
    if mbc == 1 then
      if a < 0x2000 then ram_enable = (v & 0x0F) == 0x0A
      elseif a < 0x4000 then
        rom_bank = v & 0x1F
        if rom_bank == 0 then rom_bank = 1 end
      elseif a < 0x6000 then
        if mbc1_mode == 0 then mbc1_hi = v & 0x03 else ram_bank = v & 0x03 end
      else mbc1_mode = v & 0x01 end
      return
    end
    if mbc == 2 then
      if a < 0x4000 then
        if (a & 0x0100) == 0 then ram_enable = (v & 0x0F) == 0x0A
        else
          rom_bank = v & 0x0F
          if rom_bank == 0 then rom_bank = 1 end
        end
      end
      return
    end
    if mbc == 3 then
      if a < 0x2000 then ram_enable = (v & 0x0F) == 0x0A
      elseif a < 0x4000 then
        rom_bank = v & 0x7F
        if rom_bank == 0 then rom_bank = 1 end
      elseif a < 0x6000 then rtc_sel = v
      else
        if rtc_latch == 0 and v == 1 then rtc_latch = 1 end
        if v == 0 then rtc_latch = 0 end
      end
      return
    end
    if mbc == 5 then
      if a < 0x2000 then ram_enable = (v & 0x0F) == 0x0A
      elseif a < 0x3000 then rom_bank = (rom_bank & 0x100) | v
      elseif a < 0x4000 then rom_bank = (rom_bank & 0xFF) | ((v & 0x01) << 8)
      elseif a < 0x6000 then ram_bank = v & 0x0F end
      return
    end
  end

  eff_rom_bank = function()
    if mbc == 1 and mbc1_mode == 0 then
      local b = (mbc1_hi << 5) | rom_bank
      if b == 0 then b = 1 end
      return b
    end
    return rom_bank
  end

  wr = function(a, v)
    v = v & 0xFF
    if a < 0x8000 then mbc_write(a, v); return end
    if a < 0xA000 then vram[a - 0x8000] = v; return end
    if a < 0xC000 then
      if mbc == 2 then
        if ram_enable then eram[a - 0xA000] = v & 0x0F; eram_dirty = true end
        return
      end
      if not ram_enable or ram_size == 0 then return end
      local off = a - 0xA000
      if ram_size <= 8192 then eram[off] = v else eram[ram_bank * 8192 + off] = v end
      eram_dirty = true
      return
    end
    if a < 0xE000 then wram[a - 0xC000] = v; return end
    if a < 0xFE00 then wram[a - 0xE000] = v; return end -- echo RAM
    if a < 0xFEA0 then oam[a - 0xFE00] = v; return end
    if a < 0xFF00 then return end
    if a < 0xFF80 then
      local r = a - 0xFF00
      if r == 0x00 then joy_sel = v & 0x30; return end
      if r == 0x04 then div16 = 0; div_acc = 0; return end
      if r == 0x05 then tima = v; return end
      if r == 0x06 then tma = v; return end
      if r == 0x07 then tac = v & 0x07; return end
      if r == 0x0F then IF = v & 0x1F; return end
      if r == 0x46 then do_dma(v); return end
      if r >= 0x10 and r <= 0x26 then return end -- APU: ignore
      io[r] = v
      return
    end
    if a < 0xFFFF then hram[a - 0xFF80] = v; return end
    IE = v
  end

  -- (rom_byte already applies eff_rom_bank for 0x4000..0x7FFF.)

  ------------------------------------------------------------------ CPU helpers
  -- Flag bits in F: Z=0x80 N=0x40 H=0x20 C=0x10 (low nibble always 0).
  local function rget(i)
    if i == 0 then return B
    elseif i == 1 then return C
    elseif i == 2 then return D
    elseif i == 3 then return E
    elseif i == 4 then return H
    elseif i == 5 then return L
    elseif i == 6 then return rd(H * 256 + L)
    else return A end
  end
  local function rset(i, v)
    v = v & 0xFF
    if i == 0 then B = v
    elseif i == 1 then C = v
    elseif i == 2 then D = v
    elseif i == 3 then E = v
    elseif i == 4 then H = v
    elseif i == 5 then L = v
    elseif i == 6 then wr(H * 256 + L, v)
    else A = v end
  end
  local function imm8()
    local v = rd(PC)
    PC = PC + 1
    return v
  end
  local function imm16()
    local lo = imm8()
    return lo + imm8() * 256
  end
  local function push(v)
    SP = SP - 1; wr(SP, (v >> 8) & 0xFF)
    SP = SP - 1; wr(SP, v & 0xFF)
    SP = SP & 0xFFFF
  end
  local function pop()
    local lo = rd(SP); SP = (SP + 1) & 0xFFFF
    local hi = rd(SP); SP = (SP + 1) & 0xFFFF
    return hi * 256 + lo
  end

  -- 8-bit ALU; each sets F and returns the result byte.
  local function add8(a, b, c)
    local r = a + b + c
    local f = 0
    if r > 0xFF then f = 0x10 end
    if (a & 0x0F) + (b & 0x0F) + c > 0x0F then f = f + 0x20 end
    if (r & 0xFF) == 0 then f = f + 0x80 end
    F = f
    return r & 0xFF
  end
  local function sub8(a, b, c)
    local r = a - b - c
    local f = 0x40
    if r < 0 then f = f + 0x10 end
    if (a & 0x0F) - (b & 0x0F) - c < 0 then f = f + 0x20 end
    if (r & 0xFF) == 0 then f = f + 0x80 end
    F = f
    return r & 0xFF
  end
  local function cp8(a, b)
    local r = a - b
    local f = 0x40
    if r < 0 then f = f + 0x10 end
    if (a & 0x0F) - (b & 0x0F) < 0 then f = f + 0x20 end
    if (r & 0xFF) == 0 then f = f + 0x80 end
    F = f
  end
  local function logic(op, a, b) -- op 0=AND 1=XOR 2=OR
    local r
    if op == 0 then r = a & b; F = 0x20
    elseif op == 1 then r = a ~ b; F = 0
    else r = a | b; F = 0 end
    if r == 0 then F = F + 0x80 end
    return r & 0xFF
  end
  local function inc8(v)
    v = (v + 1) & 0xFF
    F = (F & 0x10) + ((v & 0x0F) == 0 and 0x20 or 0) + (v == 0 and 0x80 or 0)
    return v
  end
  local function dec8(v)
    v = (v - 1) & 0xFF
    F = (F & 0x10) + 0x40 + ((v & 0x0F) == 0x0F and 0x20 or 0) + (v == 0 and 0x80 or 0)
    return v
  end
  local function add_hl(v)
    local hl = H * 256 + L
    local r = hl + v
    F = (F & 0x80) + ((hl & 0x0FFF) + (v & 0x0FFF) > 0x0FFF and 0x20 or 0)
      + (r > 0xFFFF and 0x10 or 0)
    r = r & 0xFFFF
    H, L = r >> 8, r & 0xFF
  end
  local function rlc(v)
    local c = (v >> 7) & 1
    v = ((v << 1) & 0xFF) | c
    F = (c ~= 0 and 0x10 or 0) + (v == 0 and 0x80 or 0)
    return v
  end
  local function rrc(v)
    local c = v & 1
    v = (v >> 1) | (c << 7)
    F = (c ~= 0 and 0x10 or 0) + (v == 0 and 0x80 or 0)
    return v
  end
  local function rl(v)
    local c = (F >> 4) & 1
    local nc = (v >> 7) & 1
    v = ((v << 1) & 0xFF) | c
    F = (nc ~= 0 and 0x10 or 0) + (v == 0 and 0x80 or 0)
    return v
  end
  local function rr(v)
    local c = (F >> 4) & 1
    local nc = v & 1
    v = (v >> 1) | (c << 7)
    F = (nc ~= 0 and 0x10 or 0) + (v == 0 and 0x80 or 0)
    return v
  end
  local function sla(v)
    local c = (v >> 7) & 1
    v = (v << 1) & 0xFF
    F = (c ~= 0 and 0x10 or 0) + (v == 0 and 0x80 or 0)
    return v
  end
  local function sra(v)
    local c = v & 1
    v = (v >> 1) | (v & 0x80)
    F = (c ~= 0 and 0x10 or 0) + (v == 0 and 0x80 or 0)
    return v
  end
  local function swap(v)
    v = ((v & 0x0F) << 4) | (v >> 4)
    F = (v == 0 and 0x80 or 0)
    return v
  end
  local function srl(v)
    local c = v & 1
    v = v >> 1
    F = (c ~= 0 and 0x10 or 0) + (v == 0 and 0x80 or 0)
    return v
  end

  ------------------------------------------------------------------ opcode tables
  local OPS, OPS_CB = {}, {}

  -- 0x00 NOP, 0x10 STOP, 0x76 HALT, 0xF3 DI, 0xFB EI, 0x27 DAA, 0x2F CPL,
  -- 0x37 SCF, 0x3F CCF, 0x07 RLCA, 0x0F RRCA, 0x17 RLA, 0x1F RRA
  OPS[0x00] = function() return 4 end
  OPS[0x10] = function() PC = PC + 1; halted = true; return 4 end -- STOP: skip next byte, halt
  OPS[0x76] = function() halted = true; return 4 end
  OPS[0xF3] = function() IME = false; ei_delay = 0; return 4 end
  OPS[0xFB] = function() ei_delay = 2; return 4 end -- takes effect after next instruction
  OPS[0x27] = function() -- DAA
    local a, adj = A, 0
    if (F & 0x20) ~= 0 or (a & 0x0F) > 9 then adj = adj + 0x06 end
    if (F & 0x10) ~= 0 or a > 0x99 then adj = adj + 0x60; F = (F & 0xEF) + 0x10
    else F = F & 0xEF end
    if (F & 0x40) ~= 0 then a = (a - adj) & 0xFF else a = (a + adj) & 0xFF end
    F = (F & 0x50) + (a == 0 and 0x80 or 0)
    A = a
    return 4
  end
  OPS[0x2F] = function() A = (~A) & 0xFF; F = F | 0x60; return 4 end -- CPL: N,H set
  OPS[0x37] = function() F = (F & 0x80) + 0x10; return 4 end -- SCF
  OPS[0x3F] = function() F = (F & 0x80) + ((F & 0x10) ~= 0 and 0 or 0x10); return 4 end -- CCF
  OPS[0x07] = function() A = rlc(A); F = F & 0x10; return 4 end -- RLCA: Z always 0
  OPS[0x0F] = function() A = rrc(A); F = F & 0x10; return 4 end
  OPS[0x17] = function() A = rl(A); F = F & 0x10; return 4 end
  OPS[0x1F] = function() A = rr(A); F = F & 0x10; return 4 end

  -- Generated regular groups.
  for r = 0, 7 do
    -- INC r (0x04 + r*8), DEC r (0x05 + r*8), LD r,n (0x06 + r*8)
    local rg = r
    OPS[0x04 + rg * 8] = function() rset(rg, inc8(rget(rg))); return rg == 6 and 12 or 4 end
    OPS[0x05 + rg * 8] = function() rset(rg, dec8(rget(rg))); return rg == 6 and 12 or 4 end
    OPS[0x06 + rg * 8] = function() rset(rg, imm8()); return rg == 6 and 12 or 8 end
    -- LD r,r' 0x40..0x7F (except HALT 0x76)
    for s = 0, 7 do
      local ss = s
      if not (rg == 6 and ss == 6) then
        OPS[0x40 + rg * 8 + ss] = function()
          rset(rg, rget(ss))
          return (rg == 6 or ss == 6) and 8 or 4
        end
      end
    end
    -- ALU A,r 0x80..0xBF
    local alu = {
      function(v) A = add8(A, v, 0) end,
      function(v) A = add8(A, v, (F >> 4) & 1) end,
      function(v) A = sub8(A, v, 0) end,
      function(v) A = sub8(A, v, (F >> 4) & 1) end,
      function(v) A = logic(0, A, v) end,
      function(v) A = logic(1, A, v) end,
      function(v) A = logic(2, A, v) end,
      function(v) cp8(A, v) end,
    }
    for g = 0, 7 do
      local gg = g
      OPS[0x80 + gg * 8 + rg] = function()
        alu[gg + 1](rget(rg))
        return rg == 6 and 8 or 4
      end
    end
    -- CB: rotate/shift group 0x00..0x3F, BIT 0x40..0x7F, RES 0x80..0xBF, SET 0xC0..0xFF
    -- NOTE: the rotate-right function is `rr`; the loop variable above is
    -- deliberately named `rg` so it does not shadow it (that shadowing put
    -- a number into cbshift[4] and crashed every CB 0x18..0x1F / RR r).
    local cbshift = { rlc, rrc, rl, rr, sla, sra, swap, srl }
    for g = 0, 7 do
      local gg = g
      OPS_CB[gg * 8 + rg] = function()
        rset(rg, cbshift[gg + 1](rget(rg)))
        return rg == 6 and 16 or 8
      end
      OPS_CB[0x40 + gg * 8 + rg] = function() -- BIT g,r
        local v = rget(rg)
        F = (F & 0x10) + 0x20 + (((v >> gg) & 1) == 0 and 0x80 or 0)
        return rg == 6 and 12 or 8
      end
      OPS_CB[0x80 + gg * 8 + rg] = function() -- RES g,r
        rset(rg, rget(rg) & (~(1 << gg)))
        return rg == 6 and 16 or 8
      end
      OPS_CB[0xC0 + gg * 8 + rg] = function() -- SET g,r
        rset(rg, rget(rg) | (1 << gg))
        return rg == 6 and 16 or 8
      end
    end
  end

  -- 16-bit loads / inc / dec / add
  local rr16 = {
    function() return B * 256 + C end,
    function() return D * 256 + E end,
    function() return H * 256 + L end,
    function() return SP end,
  }
  local wr16 = {
    function(v) B, C = (v >> 8) & 0xFF, v & 0xFF end,
    function(v) D, E = (v >> 8) & 0xFF, v & 0xFF end,
    function(v) H, L = (v >> 8) & 0xFF, v & 0xFF end,
    function(v) SP = v & 0xFFFF end,
  }
  for i = 0, 3 do
    local ii = i
    OPS[0x01 + ii * 0x10] = function() wr16[ii + 1](imm16()); return 12 end -- LD rr,nn
    OPS[0x03 + ii * 0x10] = function() wr16[ii + 1]((rr16[ii + 1]() + 1) & 0xFFFF); return 8 end
    OPS[0x0B + ii * 0x10] = function() wr16[ii + 1]((rr16[ii + 1]() - 1) & 0xFFFF); return 8 end
    OPS[0x09 + ii * 0x10] = function() add_hl(rr16[ii + 1]()); return 8 end -- ADD HL,rr
    OPS[0xC5 + ii * 0x10] = function() -- PUSH rr (AF for i=3)
      if ii == 3 then push(A * 256 + (F & 0xF0)) else push(rr16[ii + 1]()) end
      return 16
    end
    OPS[0xC1 + ii * 0x10] = function() -- POP rr
      local v = pop()
      if ii == 3 then A, F = (v >> 8) & 0xFF, v & 0xF0 else wr16[ii + 1](v) end
      return 12
    end
  end

  -- Memory / indirect loads and stores
  OPS[0x02] = function() wr(B * 256 + C, A); return 8 end -- LD (BC),A
  OPS[0x12] = function() wr(D * 256 + E, A); return 8 end -- LD (DE),A
  OPS[0x22] = function() local a = H * 256 + L; wr(a, A); local v = (a + 1) & 0xFFFF; H, L = v >> 8, v & 0xFF; return 8 end -- LD (HL+),A
  OPS[0x32] = function() local a = H * 256 + L; wr(a, A); local v = (a - 1) & 0xFFFF; H, L = v >> 8, v & 0xFF; return 8 end -- LD (HL-),A
  OPS[0x0A] = function() A = rd(B * 256 + C); return 8 end -- LD A,(BC)
  OPS[0x1A] = function() A = rd(D * 256 + E); return 8 end -- LD A,(DE)
  OPS[0x2A] = function() local a = H * 256 + L; A = rd(a); local v = (a + 1) & 0xFFFF; H, L = v >> 8, v & 0xFF; return 8 end -- LD A,(HL+)
  OPS[0x3A] = function() local a = H * 256 + L; A = rd(a); local v = (a - 1) & 0xFFFF; H, L = v >> 8, v & 0xFF; return 8 end -- LD A,(HL-)
  OPS[0xE0] = function() wr(0xFF00 + imm8(), A); return 12 end -- LDH (n),A
  OPS[0xF0] = function() A = rd(0xFF00 + imm8()); return 12 end -- LDH A,(n)
  OPS[0xE2] = function() wr(0xFF00 + C, A); return 8 end -- LD (C),A
  OPS[0xF2] = function() A = rd(0xFF00 + C); return 8 end -- LD A,(C)
  OPS[0xEA] = function() wr(imm16(), A); return 16 end -- LD (nn),A
  OPS[0xFA] = function() A = rd(imm16()); return 16 end -- LD A,(nn)
  OPS[0x08] = function() local a = imm16(); wr(a, SP & 0xFF); wr(a + 1, (SP >> 8) & 0xFF); return 20 end -- LD (nn),SP
  OPS[0xF8] = function() -- LD HL,SP+n (signed)
    local n = imm8()
    if n >= 0x80 then n = n - 0x100 end
    local r = SP + n
    F = ((SP & 0x0F) + (n & 0x0F) > 0x0F and 0x20 or 0) + ((SP & 0xFF) + (n & 0xFF) > 0xFF and 0x10 or 0)
    r = r & 0xFFFF
    H, L = r >> 8, r & 0xFF
    return 12
  end
  OPS[0xF9] = function() SP = H * 256 + L; return 8 end -- LD SP,HL
  OPS[0xE8] = function() -- ADD SP,n (signed)
    local n = imm8()
    if n >= 0x80 then n = n - 0x100 end
    F = ((SP & 0x0F) + (n & 0x0F) > 0x0F and 0x20 or 0) + ((SP & 0xFF) + (n & 0xFF) > 0xFF and 0x10 or 0)
    SP = (SP + n) & 0xFFFF
    return 16
  end
  -- ALU A,n
  OPS[0xC6] = function() A = add8(A, imm8(), 0); return 8 end
  OPS[0xCE] = function() A = add8(A, imm8(), (F >> 4) & 1); return 8 end
  OPS[0xD6] = function() A = sub8(A, imm8(), 0); return 8 end
  OPS[0xDE] = function() A = sub8(A, imm8(), (F >> 4) & 1); return 8 end
  OPS[0xE6] = function() A = logic(0, A, imm8()); return 8 end
  OPS[0xEE] = function() A = logic(1, A, imm8()); return 8 end
  OPS[0xF6] = function() A = logic(2, A, imm8()); return 8 end
  OPS[0xFE] = function() cp8(A, imm8()); return 8 end

  -- Jumps, calls, returns, restarts
  local function jr(cond)
    local n = imm8()
    if n >= 0x80 then n = n - 0x100 end
    if cond then PC = (PC + n) & 0xFFFF; return 12 end
    return 8
  end
  OPS[0x18] = function() return jr(true) end
  OPS[0x20] = function() return jr((F & 0x80) == 0) end -- JR NZ
  OPS[0x28] = function() return jr((F & 0x80) ~= 0) end -- JR Z
  OPS[0x30] = function() return jr((F & 0x10) == 0) end -- JR NC
  OPS[0x38] = function() return jr((F & 0x10) ~= 0) end -- JR C
  local function jp(cond)
    local a = imm16()
    if cond then PC = a; return 16 end
    return 12
  end
  OPS[0xC3] = function() PC = imm16(); return 16 end
  OPS[0xC2] = function() return jp((F & 0x80) == 0) end
  OPS[0xCA] = function() return jp((F & 0x80) ~= 0) end
  OPS[0xD2] = function() return jp((F & 0x10) == 0) end
  OPS[0xDA] = function() return jp((F & 0x10) ~= 0) end
  OPS[0xE9] = function() PC = H * 256 + L; return 4 end -- JP (HL)
  local function call(cond)
    local a = imm16()
    if cond then push(PC); PC = a; return 24 end
    return 12
  end
  OPS[0xCD] = function() return call(true) end
  OPS[0xC4] = function() return call((F & 0x80) == 0) end
  OPS[0xCC] = function() return call((F & 0x80) ~= 0) end
  OPS[0xD4] = function() return call((F & 0x10) == 0) end
  OPS[0xDC] = function() return call((F & 0x10) ~= 0) end
  local function ret(cond)
    if cond then PC = pop(); return 20 end
    return 8
  end
  OPS[0xC9] = function() PC = pop(); return 16 end
  OPS[0xC0] = function() return ret((F & 0x80) == 0) end
  OPS[0xC8] = function() return ret((F & 0x80) ~= 0) end
  OPS[0xD0] = function() return ret((F & 0x10) == 0) end
  OPS[0xD8] = function() return ret((F & 0x10) ~= 0) end
  OPS[0xD9] = function() PC = pop(); IME = true; return 16 end -- RETI
  for i = 0, 7 do
    local ii = i
    OPS[0xC7 + ii * 8] = function() push(PC); PC = ii * 8; return 16 end -- RST n
  end
  OPS[0xCB] = function()
    local cb = rd(PC); PC = PC + 1
    local fn = OPS_CB[cb]
    if fn then return fn() end
    return 8
  end
  -- Undefined opcodes (0xD3, 0xDB, 0xDD, 0xE3, 0xE4, 0xEB, 0xEC, 0xED, 0xF4, 0xFC, 0xFD):
  -- no handler in OPS -> step() treats them as NOP (4 cycles). Real hardware locks
  -- up on some; games never emit them.

  ------------------------------------------------------------------ interrupts
  local function service_interrupts()
    local pending = IE & IF & 0x1F
    if pending == 0 then return 0 end
    if not IME then return 0 end
    local vec, bit = 0x40, 0x01
    if (pending & 0x02) ~= 0 then vec, bit = 0x48, 0x02
    elseif (pending & 0x04) ~= 0 then vec, bit = 0x50, 0x04
    elseif (pending & 0x08) ~= 0 then vec, bit = 0x58, 0x08
    elseif (pending & 0x10) ~= 0 then vec, bit = 0x60, 0x10 end
    IF = IF & (~bit)
    IME = false
    halted = false
    push(PC)
    PC = vec
    return 20
  end

  local function step()
    if halted then
      -- Wake as soon as any enabled interrupt is pending (even with IME off).
      if (IE & IF & 0x1F) ~= 0 then halted = false end
      return 4
    end
    local op = rd(PC)
    PC = (PC + 1) & 0xFFFF
    local fn = OPS[op]
    local cyc = 4
    if fn then cyc = fn() or 4 end
    if ei_delay > 0 then
      ei_delay = ei_delay - 1
      if ei_delay == 0 then IME = true end
    end
    cyc = cyc + service_interrupts()
    return cyc
  end

  ------------------------------------------------------------------ timer + PPU timing
  local frame_ready = false
  local stat_lyc_flag = false

  local function ppu_advance(cyc)
    local lcdc = io[0x40] or 0
    if (lcdc & 0x80) == 0 then
      if ly ~= 0 then ly = 0; line_cyc = 0 end
      -- Real hardware: with the LCD off, LY reads 0 and STAT reads mode 0
      -- (HBlank). Games poll STAT for mode 0 before touching VRAM; a stale
      -- mode (e.g. VBlank left over from before the LCD went off) deadlocks
      -- them in that poll loop forever. 2048-gb did exactly this.
      if stat_mode ~= 0 then stat_mode = 0 end
      stat_lyc_flag = false
      local st = io[0x41] or 0
      io[0x41] = (st & 0x78) | 0
      return
    end
    line_cyc = line_cyc + cyc
    while line_cyc >= 456 do
      line_cyc = line_cyc - 456
      ly = ly + 1
      if ly == 144 then
        IF = IF | 0x01 -- VBlank interrupt
        stat_mode = 1
        frame_count = frame_count + 1
        frame_ready = true
      elseif ly == 154 then
        ly = 0
      end
      -- STAT: LYC compare
      local lyc = io[0x45] or 0
      local match = (ly == lyc)
      if match and not stat_lyc_flag and (io[0x41] or 0) & 0x40 ~= 0 then
        IF = IF | 0x02
      end
      stat_lyc_flag = match
      -- STAT mode bits (approximate; mode 2: 0-79, mode 3: 80-251, mode 0: 252-455)
      if ly < 144 then stat_mode = 2 end
    end
    if ly < 144 then
      local m = 2
      if line_cyc >= 252 then m = 0 elseif line_cyc >= 80 then m = 3 end
      if m ~= stat_mode then
        stat_mode = m
        local st = io[0x41] or 0
        if (m == 0 and (st & 0x08) ~= 0) or (m == 2 and (st & 0x20) ~= 0) then
          IF = IF | 0x02
        end
      end
    end
    local st = io[0x41] or 0
    io[0x41] = (st & 0x78) | (stat_lyc_flag and 0x04 or 0) | stat_mode
  end

  local function timer_advance(cyc)
    div_acc = div_acc + cyc
    while div_acc >= 256 do
      div_acc = div_acc - 256
      div16 = (div16 + 1) & 0xFFFF
    end
    if (tac & 0x04) ~= 0 then
      local th = 1024
      if (tac & 0x03) == 1 then th = 16
      elseif (tac & 0x03) == 2 then th = 64
      elseif (tac & 0x03) == 3 then th = 256 end
      tima_acc = tima_acc + cyc
      while tima_acc >= th do
        tima_acc = tima_acc - th
        tima = tima + 1
        if tima > 0xFF then
          tima = tma
          IF = IF | 0x04
        end
      end
    end
  end

  local function advance(cyc)
    cycles_total = cycles_total + cyc
    timer_advance(cyc)
    ppu_advance(cyc)
  end

  local function run_cycles(n)
    local done = 0
    while done < n do
      local c = step()
      advance(c)
      done = done + c
    end
    return done
  end

  local function run_frame()
    frame_ready = false
    local target = cycles_total + 70224
    while cycles_total < target and not frame_ready do
      local c = step()
      advance(c)
    end
    return frame_ready
  end

  ------------------------------------------------------------------ PPU: frame render
  local function render_frame()
    local lcdc = io[0x40] or 0
    if (lcdc & 0x80) == 0 then return end
    local bgp, obp0, obp1 = io[0x47] or 0, io[0x48] or 0, io[0x49] or 0
    local pal_bg = { bgp & 3, (bgp >> 2) & 3, (bgp >> 4) & 3, (bgp >> 6) & 3 }
    local pal_o0 = { obp0 & 3, (obp0 >> 2) & 3, (obp0 >> 4) & 3, (obp0 >> 6) & 3 }
    local pal_o1 = { obp1 & 3, (obp1 >> 2) & 3, (obp1 >> 4) & 3, (obp1 >> 6) & 3 }
    local scx, scy = io[0x43] or 0, io[0x42] or 0
    local wx, wy = io[0x4B] or 0, io[0x4A] or 0
    local bg_map = (lcdc & 0x08) ~= 0 and 0x1C00 or 0x1800
    local win_map = (lcdc & 0x40) ~= 0 and 0x1C00 or 0x1800
    local unsigned = (lcdc & 0x10) ~= 0
    local spr_h = (lcdc & 0x04) ~= 0 and 16 or 8
    local bg_on = (lcdc & 0x01) ~= 0
    local spr_on = (lcdc & 0x02) ~= 0
    local win_on = (lcdc & 0x20) ~= 0

    -- Tile-row cache: sequential x mostly stays in one tile.
    local cache_key, cache_b1, cache_b2 = -1, 0, 0
    local function tile_pixel(map_base, px, py)
      local tc, tr = (px >> 3) & 31, (py >> 3) & 31
      local key = map_base + tr * 32 + tc
      local b1, b2
      if key == cache_key then
        b1, b2 = cache_b1, cache_b2
      else
        local id = vram[key]
        local addr
        if unsigned then addr = id * 16
        else
          local sid = id >= 128 and id - 256 or id
          addr = 0x1000 + sid * 16
        end
        local row = (py & 7) * 2
        b1, b2 = vram[addr + row], vram[addr + row + 1]
        cache_key, cache_b1, cache_b2 = key, b1, b2
      end
      local bit = 7 - (px & 7)
      return ((b2 >> bit) & 1) * 2 + ((b1 >> bit) & 1)
    end

    for y = 0, 143 do
      local row_base = y * 160
      -- Sprites covering this line (max 10, OAM order = priority).
      local line_spr = nil
      if spr_on then
        line_spr = {}
        local n = 0
        for i = 0, 39 do
          local sy = oam[i * 4]
          local top = sy - 16
          if y >= top and y < top + spr_h then
            n = n + 1
            line_spr[n] = i
            if n >= 10 then break end
          end
        end
        if n == 0 then line_spr = nil end
      end
      local win_active = win_on and y >= wy and (wx - 7) < 160
      for x = 0, 159 do
        local color
        if win_active and x >= wx - 7 then
          color = tile_pixel(win_map, x - (wx - 7), y - wy)
        elseif bg_on then
          color = tile_pixel(bg_map, (x + scx) & 0xFF, (y + scy) & 0xFF)
        else
          color = 0
        end
        local shade = pal_bg[color + 1]
        if line_spr then
          -- Lowest OAM index wins: iterate backwards so index 0 draws last.
          for si = #line_spr, 1, -1 do
            local i = line_spr[si]
            local sx = oam[i * 4 + 1] - 8
            local px = x - sx
            if px >= 0 and px < 8 then
              local tile = oam[i * 4 + 2]
              local attr = oam[i * 4 + 3]
              local sy = oam[i * 4] - 16
              local srow = y - sy
              if (attr & 0x40) ~= 0 then srow = spr_h - 1 - srow end
              local tbase = tile
              if spr_h == 16 then tbase = tile & 0xFE end
              local a = tbase * 16 + srow * 2
              local b1, b2 = vram[a], vram[a + 1]
              local bit = (attr & 0x20) ~= 0 and px or (7 - px)
              local sc = ((b2 >> bit) & 1) * 2 + ((b1 >> bit) & 1)
              if sc ~= 0 then
                if (attr & 0x80) == 0 or color == 0 then
                  local pal = (attr & 0x10) ~= 0 and pal_o1 or pal_o0
                  shade = pal[sc + 1]
                end
              end
            end
          end
        end
        fb[row_base + x + 1] = shade
      end
    end
  end

  ------------------------------------------------------------------ joypad / saves / state
  local BTN_BITS = { right = 0x01, left = 0x02, up = 0x04, down = 0x08,
                     a = 0x10, b = 0x20, select = 0x40, start = 0x80 }
  local function set_button(name, pressed)
    local bit = BTN_BITS[name]
    if not bit then return end
    local was = (joy & bit) ~= 0
    if pressed then
      joy = joy | bit
      if not was then
        -- Joypad interrupt only when the pressed button is in the selected nibble.
        local dir = bit <= 0x08 and (joy_sel & 0x20) == 0
        local btn = bit >= 0x10 and (joy_sel & 0x10) == 0
        if dir or btn then IF = IF | 0x10 end
      end
    else
      joy = joy & (~bit)
    end
  end

  local function table_to_string(t, n)
    local parts, chunk = {}, {}
    for i = 0, n - 1 do
      chunk[#chunk + 1] = string.char(t[i] or 0)
      if #chunk >= 512 then parts[#parts + 1] = table.concat(chunk); chunk = {} end
    end
    if #chunk > 0 then parts[#parts + 1] = table.concat(chunk) end
    return table.concat(parts)
  end

  local function save_battery()
    if not cart.battery or ram_size == 0 then return nil end
    return table_to_string(eram, ram_size)
  end
  local function load_battery(s)
    if not s or ram_size == 0 then return false end
    local n = #s
    if n > ram_size then n = ram_size end
    for i = 0, n - 1 do eram[i] = string.byte(s, i + 1) end
    eram_dirty = false
    return true
  end

  local function save_state()
    local parts = {}
    local function w8(v) parts[#parts + 1] = string.char(v & 0xFF) end
    local function w16(v) w8(v); w8((v >> 8) & 0xFF) end
    local function wtab(t, n) parts[#parts + 1] = table_to_string(t, n) end
    parts[#parts + 1] = "GBS1"
    w8(mbc); w8(rom_bank); w8(ram_bank); w8(ram_enable and 1 or 0)
    w8(mbc1_mode); w8(mbc1_hi); w8(rtc_sel)
    w16(div16); w8(tima); w8(tma); w8(tac); w16(div_acc); w16(tima_acc)
    w8(ly); w16(line_cyc); w8(IE); w8(IF)
    w8(A); w8(F); w8(B); w8(C); w8(D); w8(E); w8(H); w8(L)
    w16(SP); w16(PC)
    w8(IME and 1 or 0); w8(halted and 1 or 0)
    w8(frame_count & 0xFF); w8((frame_count >> 8) & 0xFF)
    w8((frame_count >> 16) & 0xFF); w8((frame_count >> 24) & 0xFF)
    w16(ram_size)
    wtab(eram, ram_size)
    wtab(vram, 8192); wtab(wram, 8192); wtab(oam, 160); wtab(hram, 128)
    for i = 0, 0x7F do w8(io[i] or 0) end
    return table.concat(parts)
  end

  local function load_state(s)
    if type(s) ~= "string" or #s < 60 or s:sub(1, 4) ~= "GBS1" then
      return nil, "bad save state"
    end
    local p = 5
    local function r8()
      local v = string.byte(s, p) or 0
      p = p + 1
      return v
    end
    local function r16()
      local v = r8()
      return v + r8() * 256
    end
    local function rtab(t, n)
      for i = 0, n - 1 do t[i] = string.byte(s, p + i) or 0 end
      p = p + n
    end
    r8() -- mbc (must match; stored for the record, core keeps its own)
    rom_bank = r8(); ram_bank = r8()
    ram_enable = r8() ~= 0
    mbc1_mode = r8(); mbc1_hi = r8(); rtc_sel = r8()
    div16 = r16(); tima = r8(); tma = r8(); tac = r8()
    div_acc = r16(); tima_acc = r16()
    ly = r8(); line_cyc = r16(); IE = r8(); IF = r8()
    A = r8(); F = r8(); B = r8(); C = r8(); D = r8(); E = r8(); H = r8(); L = r8()
    SP = r16(); PC = r16()
    IME = r8() ~= 0; halted = r8() ~= 0
    frame_count = r8() + r8() * 256 + r8() * 65536 + r8() * 16777216
    local rs = r16()
    if rs ~= ram_size then return nil, "RAM size mismatch" end
    rtab(eram, ram_size)
    rtab(vram, 8192); rtab(wram, 8192); rtab(oam, 160); rtab(hram, 128)
    for i = 0, 0x7F do io[i] = r8() end
    eram_dirty = true
    frame_ready = false
    return true
  end

  ------------------------------------------------------------------ public API
  local self = {
    fb = fb,
    title = h.title or "Game Boy",
    mbc = mbc,
    battery = cart.battery,
    ram_size = ram_size,
    nbanks = nbanks,
    frame_count = function() return frame_count end,
    cycles = function() return cycles_total end,
    run_frame = run_frame,
    run_cycles = run_cycles,
    render = render_frame,
    set_button = set_button,
    save_battery = save_battery,
    load_battery = load_battery,
    save_state = save_state,
    load_state = load_state,
    eram_dirty = function() return eram_dirty end,
    clear_eram_dirty = function() eram_dirty = false end,
    read = rd,
    write = wr,
    regs = function()
      return { a = A, f = F, b = B, c = C, d = D, e = E, h = H, l = L,
               pc = PC, sp = SP, ly = ly, ie = IE, i_f = IF, ime = IME }
    end,
  }
  return self
end

-- True when the cartridge-type byte has a known MBC implementation.
function GB.is_supported(cart_type)
  return CART[cart_type] ~= nil
end

return GB
