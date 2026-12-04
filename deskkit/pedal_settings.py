"""Pedal parameters and saved settings (twins of fw/dsp/pedal_params.h and fw/dsp/pedal_settings.h).

Parameters: one stable ID per editable setting; the desktop editor sets them live (`!#IIVVVV`, int16)
and reads them all back (`!sPRM`). The pedal saves them as (id, value) pairs: 256-byte records (v4; older
128-byte v2/v3 records are still read) appended to flash 0x18E000-0x18FFFF (the last 8 KB of the capture bank region), tied to the bank they were
made for by the bank header's CRC. An app "Save amps" (new captures) erases the region, so a first
record can be written together with the bank (with_bank).
"""
from dataclasses import dataclass, field
import struct
import zlib

# ---- registry (fw/dsp/pedal_params.h): id -> (name, min, max, default); values int16
PARAMS = {
    0x01: ('mode', 1, 3, 3), 0x02: ('bypass', 0, 1, 0), 0x03: ('out_level', 0, 180, 0),
    0x10: ('a_level', -240, 240, 0), 0x11: ('a_drive', -240, 240, 0), 0x12: ('a_bass', -120, 120, 0), 0x13: ('a_treble', -120, 120, 0),
    0x18: ('b_level', -240, 240, 0), 0x19: ('b_drive', -240, 240, 0), 0x1A: ('b_bass', -120, 120, 0), 0x1B: ('b_treble', -120, 120, 0),
    0x20: ('gate_on', 0, 1, 0), 0x21: ('gate_threshold', -90, -20, -60), 0x22: ('gate_range', -80, -6, -40),
    0x28: ('comp_on', 0, 1, 0), 0x29: ('comp_threshold', -60, 0, -24), 0x2A: ('comp_ratio', 1, 20, 4), 0x2B: ('comp_makeup', 0, 24, 0),
    0x30: ('rev_on', 0, 1, 0), 0x31: ('rev_mix', -40, 0, -12), 0x32: ('rev_decay', 2, 100, 18), 0x33: ('rev_tone', 1, 20, 6),
    0x36: ('rev_mod', 0, 100, 30), 0x37: ('rev_mod_rate', 1, 30, 10), 0x38: ('rev_low', 5, 20, 10),
    0x34: ('rev_predelay', 0, 39, 10), 0x35: ('rev_type', 0, 0, 0),   # reserved: was the spring (1)
    # EQ (fw/dsp/geq.h): position 0 pre (guitar input), 1 post (outputs); low cut in Hz, high cut in 100 Hz
    0x40: ('eq_on', 0, 1, 0), 0x41: ('eq_position', 0, 1, 1), 0x42: ('eq_lowcut_on', 0, 1, 0), 0x43: ('eq_lowcut_hz', 20, 300, 80),
    0x44: ('eq_highcut_on', 0, 1, 0), 0x45: ('eq_highcut', 20, 200, 80),
    0x48: ('eq_31', -120, 120, 0), 0x49: ('eq_62', -120, 120, 0), 0x4A: ('eq_125', -120, 120, 0), 0x4B: ('eq_250', -120, 120, 0),
    0x4C: ('eq_500', -120, 120, 0), 0x4D: ('eq_1k', -120, 120, 0), 0x4E: ('eq_2k', -120, 120, 0), 0x4F: ('eq_4k', -120, 120, 0),
    0x50: ('eq_8k', -120, 120, 0), 0x51: ('eq_16k', -120, 120, 0),
    # cab IRs (fw/dsp/ir_conv.h): mix in % wet, levels in 0.1 dB; the IR data is in the bank's IR block
    0x58: ('ir_on', 0, 1, 0), 0x59: ('ir_mix', 0, 100, 100), 0x5A: ('ir_a_level', -240, 120, 0), 0x5B: ('ir_b_level', -240, 120, 0),
}
EQ_BANDS = tuple(range(0x48, 0x52))
BY_NAME = {v[0]: k for k, v in PARAMS.items()}
AMP_DB = {0x10, 0x11, 0x12, 0x13, 0x18, 0x19, 0x1A, 0x1B}          # per-amp dB: 0.1 dB units (half-dB in v2 records)
TENTHS = AMP_DB | {0x03, 0x32, 0x37, 0x38, 0x45, 0x5A, 0x5B} | set(EQ_BANDS)                  # 0.1 units (dB, s, Hz, x; the high cut in kHz)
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
    elif pid in TENTHS:
        v = round(float(x) * 10)
        if abs(v / 10 - float(x)) > 1e-6:
            raise ValueError(f'{name}: 0.1 steps only ({x})')
    else:
        v = int(x) if not isinstance(x, bool) else int(x)
        if float(x) != v:
            raise ValueError(f'{name}: whole numbers only ({x})')
    if not valid(pid, v):
        raise ValueError(f'{name} out of range: {x}')
    return pid, v


def from_value(pid, v):
    return v / 10 if pid in TENTHS else v


def set_token(pid, value):
    """Console token for a live change: '#IIVVVV' (value as two's-complement int16)."""
    if not valid(pid, value):
        raise ValueError(f'parameter {pid:#04x} value {value} out of range')
    return f'#{pid:02x}{value & 0xFFFF:04x}'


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


# ---- saved settings v4 (fw/dsp/pedal_settings.h); v2 and v3 (128-byte) records are still read
MAGIC, VERSION, REC, SLOT, SECTOR = 0x3253504E, 4, 256, 128, 0x1000
MAX_PAIRS, MAX_V3, MAX_V4 = 54, 36, 78                     # v2, v3, v4 capacity
AREA = 2 * SECTOR
BANK_OFFSET = 0xE000


@dataclass
class Settings:
    params: dict = field(default_factory=dict)     # id -> value as stored (see version)
    bank_crc: int = 0
    seq: int = 0
    version: int = VERSION


def normalised(s):
    """Values in today's units (v2 stored the per-amp dB in half-dB)."""
    return {k: v * 5 if s.version == 2 and k in AMP_DB else v for k, v in s.params.items()}


def encode(s, seq):
    if not 0 < seq < 0xFFFFFFFF or len(s.params) > MAX_V4:
        raise ValueError('bad settings')
    pairs = b''
    for pid, v in s.params.items():
        if not 0 < pid < 256 or not -32768 <= v <= 32767:
            raise ValueError(f'bad pair {pid}={v}')
        if pid in PARAMS and not valid(pid, v):
            raise ValueError(f'{PARAMS[pid][0]} out of range: {v}')
        pairs += struct.pack('<Bh', pid, v)
    body = struct.pack('<IIIBBH', MAGIC, seq, s.bank_crc & 0xFFFFFFFF, VERSION, len(s.params), 0) + pairs
    body += bytes(REC - 4 - len(body))
    return body + struct.pack('<I', zlib.crc32(body))


def decode(rec):
    """Settings from the record at the start of `rec` (bytes up to the end of its sector), or None."""
    if len(rec) < SLOT:
        return None
    magic, seq, crc, ver, count, pad = struct.unpack('<IIIBBH', rec[:16])
    if magic != MAGIC or ver not in (2, 3, 4):
        return None
    n = REC if ver == 4 else SLOT
    width = 2 if ver == 2 else 3
    rec = rec[:n]
    if len(rec) != n or zlib.crc32(rec[:-4]) != struct.unpack('<I', rec[-4:])[0]:
        return None
    if pad or count > {2: MAX_PAIRS, 3: MAX_V3, 4: MAX_V4}[ver] or seq in (0, 0xFFFFFFFF):
        return None
    if any(rec[16 + width * count:-4]):
        return None
    params = {}
    for i in range(count):
        pid, v = struct.unpack('<Bb' if ver == 2 else '<Bh', rec[16 + width * i:16 + width * (i + 1)])
        if not pid or pid in params:
            return None
        params[pid] = v
    return Settings(params=params, bank_crc=crc, seq=seq, version=ver)


def latest(area):
    best = None
    for off in range(0, min(len(area), AREA) - SLOT + 1, SLOT):
        if off % REC and area[off + 12] == 4:          # v4 records are 256-aligned
            continue
        s = decode(area[off:(off // SECTOR + 1) * SECTOR])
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
