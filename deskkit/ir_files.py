"""Cab IRs for the pedal (Python twin of fw/dsp/ir_store.h; standard library only).

WAV file -> 48 kHz taps -> IR payload (USB upload and flash), and the IR block that sits at
offset 0x8000 of the capture bank region (flash 0x188000). Preparation, the same for every file:
  - WAV: PCM 16/24/32-bit integer or 32-bit float, mono or stereo (more channels: refused),
    44.1 / 48 / 88.2 / 96 kHz;
  - resampled to 48 kHz (windowed sinc, Kaiser, 64 taps per side);
  - leading silence trimmed (everything before the first sample within 60 dB of the peak,
    keeping 2 samples before it);
  - longer than 1024 taps (21.3 ms): truncated with a 64-sample raised-cosine fade-out;
  - normalised to a fixed energy (sum of squares = 1 per channel, on average for stereo, so the
    L/R balance stays): one fixed level for every IR, no per-file loudness matching
    (the NAM native-level rule). A white-noise input keeps its level through the IR.
"""
import math
import struct
import zlib

MAGIC, HDR, MAX_TAPS, MAX_CH, LIMIT = 0x3152494E, 40, 1024, 2, 8.0
BLOCK_MAGIC, BLOCK_OFFSET, BLOCK_HDR = 0x4252494E, 0x8000, 32
BLOCK_MAX = 0xE000 - BLOCK_OFFSET
RATES = (44100, 48000, 88200, 96000)
SLOTS = 'ab'


# ---- WAV
def read_wav(data):
    """bytes -> (rate, [channel samples as floats in -1..1])."""
    if len(data) < 12 or data[:4] != b'RIFF' or data[8:12] != b'WAVE':
        raise ValueError('not a WAV file')
    fmt = body = None
    pos = 12
    while pos + 8 <= len(data):
        cid, size = data[pos:pos + 4], struct.unpack('<I', data[pos + 4:pos + 8])[0]
        chunk = data[pos + 8:pos + 8 + size]
        if cid == b'fmt ':
            fmt = chunk
        elif cid == b'data':
            body = chunk
        pos += 8 + size + (size & 1)
    if fmt is None or body is None or len(fmt) < 16:
        raise ValueError('WAV without fmt/data')
    tag, ch, rate, _, align, bits = struct.unpack('<HHIIHH', fmt[:16])
    if tag == 0xFFFE and len(fmt) >= 26:
        tag = struct.unpack('<H', fmt[24:26])[0]            # WAVE_FORMAT_EXTENSIBLE: the sub-format
    if ch not in (1, 2):
        raise ValueError(f'{ch} channels: mono or stereo only')
    if rate not in RATES:
        raise ValueError(f'{rate} Hz: use 44.1, 48, 88.2 or 96 kHz')
    width = bits // 8
    if (tag, bits) not in ((1, 16), (1, 24), (1, 32), (3, 32)) or align != ch * width:
        raise ValueError(f'unsupported WAV sample format ({bits}-bit, format {tag})')
    n = len(body) // align
    out = [[0.0] * n for _ in range(ch)]
    for i in range(n):
        for c in range(ch):
            p = i * align + c * width
            if tag == 3:
                v = struct.unpack('<f', body[p:p + 4])[0]
            elif width == 2:
                v = struct.unpack('<h', body[p:p + 2])[0] / 32768
            elif width == 3:
                v = int.from_bytes(body[p:p + 3], 'little', signed=True) / 8388608
            else:
                v = struct.unpack('<i', body[p:p + 4])[0] / 2147483648
            if not math.isfinite(v):
                raise ValueError('WAV holds non-finite samples')
            out[c][i] = v
    if not n:
        raise ValueError('WAV holds no samples')
    return rate, out


def _bessel_i0(x):
    s, t, k = 1.0, 1.0, 1
    while t > 1e-12 * s:
        t *= (x / (2 * k)) ** 2
        s += t
        k += 1
    return s


_WIN = {}


def _kaiser(half, beta, steps=256):
    """Kaiser window over |d| in [0, half], tabulated (linear interpolation between points)."""
    key = (half, beta)
    if key not in _WIN:
        i0b = _bessel_i0(beta)
        _WIN[key] = [_bessel_i0(beta * math.sqrt(max(0.0, 1 - (j / steps / half) ** 2))) / i0b for j in range(half * steps + 2)]
    return _WIN[key], steps


def resample(x, rate, out_rate=48000, half=64, beta=8.6):
    """Band-limited resampling (Kaiser-windowed sinc), cut-off at the lower Nyquist."""
    if rate == out_rate:
        return list(x)
    ratio = out_rate / rate
    cutoff = min(1.0, ratio)
    win, steps = _kaiser(half, beta)
    out = []
    for m in range(int(math.ceil(len(x) * ratio))):
        t = m / ratio
        c = int(math.floor(t))
        acc = 0.0
        for k in range(max(0, c - half + 1), min(len(x), c + half + 1)):
            d = t - k
            u = abs(d) * steps
            j = int(u)
            w = win[j] + (win[j + 1] - win[j]) * (u - j)
            s = cutoff if d == 0 else math.sin(math.pi * cutoff * d) / (math.pi * d)
            acc += x[k] * s * w
        out.append(acc)
    return out


def _start(chans, db=-60):
    peak = max(abs(v) for c in chans for v in c)
    if peak <= 0:
        raise ValueError('the IR is silent')
    floor = peak * 10 ** (db / 20)
    return min(next((i for i, v in enumerate(c) if abs(v) >= floor), len(c)) for c in chans)


def prepare(rate, channels):
    """-> list of 1 or 2 channels at 48 kHz, trimmed, at most 1024 taps, fixed energy."""
    ratio = 48000 / rate
    s0 = _start(channels)                                   # crop first: only what can reach 1024 taps
    a = max(0, s0 - 70)
    b = min(len(channels[0]), s0 + int(math.ceil((MAX_TAPS + 16) / ratio)) + 70)
    chans = [resample(c[a:b], rate) for c in channels]
    start = max(0, _start(chans) - 2)
    chans = [c[start:] for c in chans]
    if len(chans[0]) > MAX_TAPS:
        fade = 64
        chans = [c[:MAX_TAPS] for c in chans]
        for c in chans:
            for i in range(fade):
                c[MAX_TAPS - fade + i] *= 0.5 * (1 + math.cos(math.pi * (i + 1) / fade))
    energy = sum(v * v for c in chans for v in c) / len(chans)
    g = 1 / math.sqrt(energy)
    chans = [[v * g for v in c] for c in chans]
    if max(abs(v) for c in chans for v in c) > LIMIT:
        raise ValueError('the IR has an extreme spike after normalising')
    return chans


def from_wav(data):
    rate, chans = read_wav(data)
    return prepare(rate, chans)


# ---- payload
def encode(name, chans):
    if len(chans) not in (1, 2) or len({len(c) for c in chans}) != 1 or not 1 <= len(chans[0]) <= MAX_TAPS:
        raise ValueError('1 or 2 channels of 1..1024 taps')
    raw = (name or '').encode('ascii', errors='replace')[:32]
    if any(b < 32 or b > 126 for b in raw):
        raise ValueError('IR name: printable ASCII only')
    out = struct.pack('<IBBH', MAGIC, len(chans), 0, len(chans[0])) + raw + bytes(32 - len(raw))
    for c in chans:
        for v in c:
            f = struct.unpack('<f', struct.pack('<f', v))[0]
            if not math.isfinite(f) or abs(f) > LIMIT:
                raise ValueError('IR values must be finite and within +-8')
            out += struct.pack('<f', f)
    return out


def decode(blob):
    """Payload -> dict(name, channels, taps, data); the firmware's rules."""
    if len(blob) < HDR:
        raise ValueError('IR payload too short')
    magic, ch, flags, taps = struct.unpack('<IBBH', blob[:8])
    if magic != MAGIC or ch not in (1, 2) or flags or not 1 <= taps <= MAX_TAPS or len(blob) != HDR + 4 * ch * taps:
        raise ValueError('bad IR payload header')
    name = blob[8:40].split(b'\0', 1)
    if (len(name) > 1 and any(name[1])) or any(b < 32 or b > 126 for b in name[0]):
        raise ValueError('bad IR name')
    vals = struct.unpack(f'<{ch * taps}f', blob[HDR:])
    if any(not math.isfinite(v) or abs(v) > LIMIT for v in vals):
        raise ValueError('IR values must be finite and within +-8')
    return dict(name=name[0].decode(), channels=ch, taps=taps,
                data=[list(vals[c * taps:(c + 1) * taps]) for c in range(ch)])


def frame_header(slot, payload):
    """USB upload header: !U, slot 'a'/'b', LE length, LE CRC-32."""
    if slot not in (0, 1):
        raise ValueError('IR slot must be A or B')
    return b'!U' + SLOTS[slot].encode() + struct.pack('<II', len(payload), zlib.crc32(payload))


# ---- flash: the IR block
def build_block(entries, bank_crc):
    """entries: {slot (0/1): payload}. -> block bytes (to be placed at bank offset 0x8000)."""
    body = b''
    for slot in sorted(entries):
        if slot not in (0, 1):
            raise ValueError('IR slot must be A or B')
        p = entries[slot]
        decode(p)
        e = struct.pack('<BBBBI', slot, 0, 0, 0, len(p)) + p
        body += e + struct.pack('<I', zlib.crc32(e))
    if BLOCK_HDR + len(body) > BLOCK_MAX:
        raise ValueError('IRs too large for the bank region')
    head = struct.pack('<7I', BLOCK_MAGIC, 1, len(entries), bank_crc & 0xFFFFFFFF, len(body), 0, 0)
    return head + struct.pack('<I', zlib.crc32(head)) + body


def parse_block(blob, bank_crc):
    """Block -> {slot: payload info}; None if erased; ValueError if invalid or for another bank."""
    if blob[:4] == b'\xff' * 4:
        return None
    if len(blob) < BLOCK_HDR:
        raise ValueError('IR block too short')
    magic, ver, count, crc_bank, total, r1, r2, crc = struct.unpack('<8I', blob[:32])
    if magic != BLOCK_MAGIC or ver != 1 or r1 or r2 or zlib.crc32(blob[:28]) != crc or count > 2 or total > BLOCK_MAX - BLOCK_HDR:
        raise ValueError('bad IR block header')
    if crc_bank != bank_crc:
        raise ValueError('IR block belongs to other captures')
    off, out = BLOCK_HDR, {}
    for _ in range(count):
        slot, a, b, c, n = struct.unpack('<BBBBI', blob[off:off + 8])
        e = blob[off:off + 8 + n]
        if slot > 1 or slot in out or a or b or c or off + 12 + n > BLOCK_HDR + total or \
                zlib.crc32(e) != struct.unpack('<I', blob[off + 8 + n:off + 12 + n])[0]:
            raise ValueError('bad IR block entry')
        info = decode(e[8:])
        out[slot] = dict(name=info['name'], channels=info['channels'], taps=info['taps'], crc32=f'{zlib.crc32(e[8:]):08x}')
        off += 12 + n
    if off != BLOCK_HDR + total:
        raise ValueError('bad IR block length')
    return out


def with_irs(bank, entries):
    """Capture bank + IR block at 0x8000 (no IRs: the bank unchanged)."""
    if not entries:
        return bank
    if len(bank) > BLOCK_OFFSET:
        raise ValueError('capture bank too large for an IR block')
    crc = struct.unpack('<I', bank[60:64])[0]
    return bank + b'\xff' * (BLOCK_OFFSET - len(bank)) + build_block(entries, crc)
