"""Capture bank for flash (twin of fw/dsp/a2_bank.h): the pedal's power-up amps.

Built from the NAM app library: the captures assigned to A/B, the last mode, per-amp
drive/level (optional; absent = native 0 dB), the output level and the model input trim.
The weights/metadata are exactly what the app uploads over USB.
"""
import struct
import zlib

from capture_protocol import WEIGHT_BYTES, META, decode_metadata

MAGIC, VERSION, HDR = 0x3142434E, 1, 64
ENTRY = 4 + META.size + WEIGHT_BYTES + 8
REGION = 0x10000
FLASH_ADDR = 0x60180000
IR_OFFSET = 0x8000                     # cab IR block (fw/dsp/ir_store.h)
MODES = {None: 0, 'a': 1, 'b': 2, 'stereo': 3}


def _half(db, lo, hi, what):
    half = round(float(db) * 2)
    if abs(half / 2 - float(db)) > 1e-9 or not lo <= half <= hi:
        raise ValueError(f'{what} out of range or not in 0.5 dB steps: {db}')
    return half


def build(entries, mode=None, output_db=0.0, trim_db=0.0):
    """entries: list of dict(slot, weights, metadata, input_db=0, output_db=0)."""
    if mode not in MODES:
        raise ValueError('mode must be None, a, b or stereo')
    slots = [e['slot'] for e in entries]
    if len(entries) > 2 or len(set(slots)) != len(slots) or any(s not in (0, 1) for s in slots):
        raise ValueError('at most one capture per slot A/B')
    need = {None: set(), 'a': {0}, 'b': {1}, 'stereo': {0, 1}}[mode]
    if not need <= set(slots):
        raise ValueError(f'mode {mode} needs captures in ' + ' and '.join('AB'[s] for s in sorted(need)))
    head = struct.pack('<8I', MAGIC, VERSION, HDR, ENTRY, len(entries), MODES[mode],
                       _half(output_db, -80, 12, 'output') & 0xFFFFFFFF,
                       _half(trim_db, -48, 48, 'input trim') & 0xFFFFFFFF) + bytes(28)
    out = head + struct.pack('<I', zlib.crc32(head))
    for e in sorted(entries, key=lambda x: x['slot']):
        w, m = e['weights'], e['metadata']
        if len(w) != WEIGHT_BYTES or len(m) != META.size:
            raise ValueError('weights/metadata have the wrong size')
        decode_metadata(m)
        body = struct.pack('<BBbb', e['slot'], 0, _half(e.get('input_db', 0), -48, 48, 'amp input'),
                           _half(e.get('output_db', 0), -48, 48, 'amp output')) + m + w + struct.pack('<I', zlib.crc32(w))
        out += body + struct.pack('<I', zlib.crc32(body))
    return out


def parse(blob):
    """Python check of a bank (same rules as the firmware); returns a summary dict."""
    if blob[:4] == b'\xff' * 4:
        return {'empty': True}
    magic, ver, hdr, ent, count, mode, out_hd, trim_hd = struct.unpack('<8I', blob[:32])
    if (magic, ver, hdr, ent) != (MAGIC, VERSION, HDR, ENTRY) or zlib.crc32(blob[:60]) != struct.unpack('<I', blob[60:64])[0] \
            or any(blob[32:60]) or count > 2 or mode > 3:
        raise ValueError('bad bank header')
    out_hd, trim_hd = struct.unpack('<ii', blob[24:32])
    entries = []
    for k in range(count):
        p = blob[HDR + k * ENTRY:HDR + (k + 1) * ENTRY]
        if len(p) != ENTRY or zlib.crc32(p[:-4]) != struct.unpack('<I', p[-4:])[0]:
            raise ValueError(f'bad entry {k}')
        slot, flags, ih, oh = struct.unpack('<BBbb', p[:4])
        w = p[4 + META.size:4 + META.size + WEIGHT_BYTES]
        if flags or slot > 1 or zlib.crc32(w) != struct.unpack('<I', p[-8:-4])[0]:
            raise ValueError(f'bad entry {k}')
        entries.append(dict(slot=slot, input_db=ih / 2, output_db=oh / 2, **decode_metadata(p[4:4 + META.size])))
    rev = {v: k for k, v in MODES.items()}
    out = {'empty': False, 'mode': rev[mode], 'output_db': out_hd / 2, 'trim_db': trim_hd / 2, 'entries': entries}
    if len(blob) > IR_OFFSET and blob[IR_OFFSET:IR_OFFSET + 4] != b'\xff' * 4:   # cab IRs (ir_files.py)
        import ir_files
        if any(b != 0xFF for b in blob[HDR + count * ENTRY:IR_OFFSET]):
            raise ValueError('bytes between the captures and the IR block')
        irs = ir_files.parse_block(blob[IR_OFFSET:0xE000], struct.unpack('<I', blob[60:64])[0])
        out['irs'] = {'ab'[k]: v for k, v in irs.items()}
    return out


def from_library(library, mode=None, output_db=0.0, trim_db=0.0):
    """Bank from the NAM app library (nam_app.Library): assigned A/B captures, their optional
    per-amp drive/level, and the library's last mode (unless one is given)."""
    from capture_protocol import convert_model
    entries = []
    for slot, capture_id in sorted(library.assigned().items()):
        info = library.get(capture_id)
        weights, metadata, _ = convert_model(library.raw(capture_id), info['name'], info['name'])
        half = lambda db: round(float(db) * 2) / 2     # bank entries hold half-dB; exact 0.1 dB rides in the settings record
        entries.append(dict(slot=slot, weights=weights, metadata=metadata,
                            input_db=half(info.get('input_db', 0.0)), output_db=half(info.get('output_db', 0.0))))
    mode = library.mode() if mode is None else mode
    have = {e['slot'] for e in entries}
    if mode == 'stereo' and have != {0, 1} or mode == 'a' and 0 not in have or mode == 'b' and 1 not in have:
        mode = None
    return build(entries, mode, output_db, trim_db)


def main():
    import argparse
    import json
    import os
    from pathlib import Path
    ap = argparse.ArgumentParser(description='Build the flash capture bank from the NAM app library.')
    ap.add_argument('--library', type=Path, default=Path(os.path.expanduser('~')) / 'tonex' / 'nam_library')
    ap.add_argument('--mode', choices=('a', 'b', 'stereo'), help='default: the library\'s last mode')
    ap.add_argument('--output-db', type=float, default=0.0, help='output level, -40..+6 dB (0 = native)')
    ap.add_argument('--trim-db', type=float, default=0.0, help='model input trim, -24..+24 dB')
    ap.add_argument('--out', type=Path, required=True)
    a = ap.parse_args()
    from nam_app import Library
    blob = from_library(Library(a.library), a.mode, a.output_db, a.trim_db)
    a.out.write_bytes(blob)
    print(json.dumps(parse(blob), indent=2))


if __name__ == '__main__':
    main()
