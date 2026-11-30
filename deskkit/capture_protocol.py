"""A2-Lite runtime wire format and .nam conversion; no serial dependency."""
import hashlib
import json
import math
import struct
import zlib

from a2_model import check_a2, permute, select, weight_count

SLOTS = 2
WEIGHT_BYTES = weight_count(3) * 4
META = struct.Struct('<BBBB32s32sf')


def slot_number(slot):
    if type(slot) is not int or not 0 <= slot < SLOTS:
        raise ValueError('slot must be 0 or 1')
    return slot


def frame_header(slot, payload, kind='U'):
    slot_number(slot)
    if kind not in ('U', 'u'):
        raise ValueError('unknown frame kind')
    if len(payload) != (WEIGHT_BYTES if kind == 'U' else META.size):
        raise ValueError('wrong payload length')
    return b'!' + kind.encode() + str(slot).encode() + struct.pack('<II', len(payload), zlib.crc32(payload))


def encode_metadata(name=None, sha256=None, loudness=None, balance_db=None):
    flags, encoded, sha = 0, b'', bytes(32)
    if name is not None:
        encoded = name.encode('ascii')
        if len(encoded) > 32 or any(c < 32 or c > 126 for c in encoded):
            raise ValueError('name must be at most 32 printable ASCII characters')
        flags |= 1
    if sha256 is not None:
        sha = bytes.fromhex(sha256)
        if len(sha) != 32:
            raise ValueError('source SHA256 must contain 64 hex digits')
        flags |= 2
    if loudness is not None:
        if not math.isfinite(loudness) or not -200 <= loudness <= 100:
            raise ValueError('loudness must be finite and between -200 and +100')
        flags |= 4
    if balance_db is not None:
        if type(balance_db) is not int or not 0 <= balance_db <= 15:
            raise ValueError('balance must be 0..15 dB attenuation')
        flags |= 8
    return META.pack(1, flags, balance_db or 0, 0, encoded, sha, loudness or 0)


def decode_metadata(payload):
    if len(payload) != META.size:
        raise ValueError('wrong metadata length')
    version, flags, balance, reserved, name, sha, loudness = META.unpack(payload)
    if version != 1 or flags & ~15 or reserved:
        raise ValueError('unknown metadata format')
    if b'\0' in name and name.split(b'\0', 1)[1].strip(b'\0'):
        raise ValueError('invalid name padding')
    name = name.rstrip(b'\0').decode('ascii')
    result = dict(name=name if flags & 1 else None, sha256=sha.hex() if flags & 2 else None,
                  loudness=loudness if flags & 4 else None, balance_db=balance if flags & 8 else None)
    encode_metadata(**result)  # same bounds as sender
    return result


def convert_model(raw, fallback_name='capture', name=None, balance_db=None):
    try:
        top = json.loads(raw)
        if not isinstance(top, dict):
            raise ValueError('capture JSON must be an object')
        try:
            model, selected = select(top, 3)
        except ValueError:
            # A full-only container gets the same actionable rejection as a plain Full.
            if top.get('architecture') == 'SlimmableContainer':
                full, _ = select(top, 8)
                if check_a2(full) == 8:
                    raise ValueError('A2-Full (8 channels) is not supported in real time; use A2-Lite')
            raise
        channels = check_a2(model)
        if channels == 8:
            raise ValueError('A2-Full (8 channels) is not supported in real time; use A2-Lite')
        if model['sample_rate'] != 48000:
            raise ValueError('runtime captures require a 48 kHz sample rate')
        weights = permute(model['weights'], channels)
        blob = struct.pack('<%df' % len(weights), *weights)
        if not all(math.isfinite(v) for v in struct.unpack('<%df' % len(weights), blob)):
            raise ValueError('weights must remain finite in float32')
        meta = dict(top.get('metadata') or {})
        meta.update(model.get('metadata') or {})
        if name is None:
            name = str(meta.get('name') or fallback_name).encode('ascii', errors='replace').decode()[:32]
        source_sha = hashlib.sha256(raw).hexdigest()
        metadata = encode_metadata(name, source_sha, meta.get('loudness'), balance_db)
    except (KeyError, IndexError, TypeError, OverflowError, struct.error) as error:
        raise ValueError('invalid A2 capture: ' + str(error)) from error
    return blob, metadata, {'source_sha256': source_sha, 'submodel': selected, 'name': name,
                            'sample_rate': 48000, 'weights': len(weights)}


def parse_slot(line):
    if not line.startswith('A2SLOT '):
        raise ValueError('not a slot report')
    result = json.loads(line[7:])
    slot_number(result['slot'])
    if type(result['valid']) is not bool or type(result['active']) is not bool:
        raise ValueError('invalid slot status')
    return result


def parse_upload(line):
    parts = line.split()
    if len(parts) != 5 or parts[0] != 'UPLOAD':
        raise ValueError('invalid upload reply')
    result = dict(p.split('=', 1) for p in (parts[1], parts[2], parts[4]))
    result['verdict'] = parts[3]
    result['slot'] = int(result['slot'])
    result['crc'] = int(result['crc'], 16)
    return result
