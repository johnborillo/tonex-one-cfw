"""Pedal parameters and saved settings (twins of fw/dsp/pedal_params.h and fw/dsp/pedal_settings.h).

Parameters: one stable ID per editable setting; the desktop editor sets them live (`!#IIVV`) and
reads them all back (`!sPRM`). The pedal saves them as (id, value) pairs: 128-byte records appended
to flash 0x18E000-0x18FFFF (the last 8 KB of the capture bank region), tied to the bank they were
made for by the bank header's CRC. An app "Save amps" (new captures) erases the region, so a first
record can be written together with the bank (with_bank).
"""
from dataclasses import dataclass, field
import struct
import zlib

# ---- registry (fw/dsp/pedal_params.h): id -> (name, min, max, default); values int8
PARAMS = {
    0x01: ('mode', 1, 3, 3),
    0x10: ('a_level', -48, 48, 0), 0x11: ('a_drive', -48, 48, 0), 0x12: ('a_bass', -24, 24, 0), 0x13: ('a_treble', -24, 24, 0),
    0x18: ('b_level', -48, 48, 0), 0x19: ('b_drive', -48, 48, 0), 0x1A: ('b_bass', -24, 24, 0), 0x1B: ('b_treble', -24, 24, 0),
    0x20: ('gate_on', 0, 1, 0), 0x21: ('gate_threshold', -90, -20, -60), 0x22: ('gate_range', -80, -6, -40),
    0x28: ('comp_on', 0, 1, 0), 0x29: ('comp_threshold', -60, 0, -24), 0x2A: ('comp_ratio', 1, 20, 4), 0x2B: ('comp_makeup', 0, 24, 0),
    0x30: ('rev_on', 0, 1, 0), 0x31: ('rev_mix', -40, 0, -12), 0x32: ('rev_decay', 2, 100, 18), 0x33: ('rev_tone', 1, 20, 6),
    0x34: ('rev_predelay', 0, 39, 10),
}
BY_NAME = {v[0]: k for k, v in PARAMS.items()}
HALF_DB = {0x10, 0x11, 0x12, 0x13, 0x18, 0x19, 0x1A, 0x1B}         # values in half-dB
TENTHS = {0x32}                                                     # reverb decay: 0.1 s units
# the rest are plain integers: on/off, mode, whole dB, ratio, kHz, ms
MODES = {'a': 1, 'b': 2, 'stereo': 3}


def valid(pid, value):
    d = PARAMS.get(pid)
    return d is not None and d[1] <= value <= d[2]


def to_value(name, x):
    """UI value -> int8 register value (dB in 0.5 dB steps, or mode name)."""
    pid = BY_NAME[name]
    if name == 'mode':
        v = MODES[x] if isinstance(x, str) else int(x)
    elif pid in HALF_DB:
        v = round(float(x) * 2)
        if abs(v / 2 - float(x)) > 1e-9:
            raise ValueError(f'{name}: 0.5 dB steps only ({x})')
    elif pid in TENTHS:
        v = round(float(x) * 10)
        if abs(v / 10 - float(x)) > 1e-9:
            raise ValueError(f'{name}: 0.1 s steps only ({x})')
    else:
        v = int(x) if not isinstance(x, bool) else int(x)
        if float(x) != v:
            raise ValueError(f'{name}: whole numbers only ({x})')
    if not valid(pid, v):
        raise ValueError(f'{name} out of range: {x}')
    return pid, v


def from_value(pid, v):
    return v / 2 if pid in HALF_DB else v / 10 if pid in TENTHS else v


def set_token(pid, value):
    """Console token for a live change: '#IIVV' (value as two's-complement int8)."""
    if not valid(pid, value):
        raise ValueError(f'parameter {pid:#04x} value {value} out of range')
    return f'#{pid:02x}{value & 0xFF:02x}'


def parse_prm(line):
    """'PRM 01=3 10=-6 ...' (hex id = decimal value) -> {id: value}."""
    if not line.startswith('PRM'):
        raise ValueError('not a PRM line')
    out = {}
    for item in line.split()[1:]:
        if '=' in item:
            k, v = item.split('=', 1)
            out[int(k, 16)] = int(v)
    return out


# ---- saved settings v2 (fw/dsp/pedal_settings.h)
MAGIC, VERSION, REC, SECTOR, MAX_PAIRS = 0x3253504E, 2, 128, 0x1000, 54
AREA = 2 * SECTOR
BANK_OFFSET = 0xE000


@dataclass
class Settings:
    params: dict = field(default_factory=dict)     # id -> int8 value
    bank_crc: int = 0
    seq: int = 0


def encode(s, seq):
    if not 0 < seq < 0xFFFFFFFF or len(s.params) > MAX_PAIRS:
        raise ValueError('bad settings')
    pairs = b''
    for pid, v in s.params.items():
        if not 0 < pid < 256 or not -128 <= v <= 127:
            raise ValueError(f'bad pair {pid}={v}')
        if pid in PARAMS and not valid(pid, v):
            raise ValueError(f'{PARAMS[pid][0]} out of range: {v}')
        pairs += struct.pack('<Bb', pid, v)
    body = struct.pack('<IIIBBH', MAGIC, seq, s.bank_crc & 0xFFFFFFFF, VERSION, len(s.params), 0) + pairs
    body += bytes(REC - 4 - len(body))
    return body + struct.pack('<I', zlib.crc32(body))


def decode(rec):
    """Settings from one record, or None if it is not a valid record."""
    if len(rec) != REC or zlib.crc32(rec[:-4]) != struct.unpack('<I', rec[-4:])[0]:
        return None
    magic, seq, crc, ver, count, pad = struct.unpack('<IIIBBH', rec[:16])
    if magic != MAGIC or ver != VERSION or pad or count > MAX_PAIRS or seq in (0, 0xFFFFFFFF):
        return None
    if any(rec[16 + 2 * count:-4]):
        return None
    params = {}
    for i in range(count):
        pid, v = struct.unpack('<Bb', rec[16 + 2 * i:18 + 2 * i])
        if not pid or pid in params:
            return None
        params[pid] = v
    return Settings(params=params, bank_crc=crc, seq=seq)


def latest(area):
    best = None
    for i in range(0, min(len(area), AREA), REC):
        s = decode(area[i:i + REC])
        if s and (best is None or s.seq > best.seq):
            best = s
    return best


def load(area, bank_crc):
    """Settings saved on the pedal for this bank (bank_crc = bank header bytes 60..63), or None."""
    s = latest(area)
    return s if s and s.bank_crc == bank_crc else None


def bank_crc(bank):
    return struct.unpack('<I', bank[60:64])[0]


def with_bank(bank, settings):
    """The 64 KB region image: bank + a first settings record (seq 1) at 0xE000."""
    if len(bank) > BANK_OFFSET:
        raise ValueError('bank too large to leave room for pedal settings')
    settings.bank_crc = bank_crc(bank)
    return bank + b'\xff' * (BANK_OFFSET - len(bank)) + encode(settings, 1)
