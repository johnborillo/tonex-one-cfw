"""Wire-format and actual C receiver/store failure tests (no USB hardware needed)."""
import ctypes
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'deskkit'))
from capture_protocol import (convert_model, encode_metadata, decode_metadata, frame_header,
                              parse_upload, parse_slot, WEIGHT_BYTES)
from test_prepare_a2_model import a2_model
from capture_upload import CaptureClient


class ProtocolTest(unittest.TestCase):
    def test_header_crc_binary_and_exact_length(self):
        blob = b'!q!O1' + bytes(WEIGHT_BYTES - 5)
        header = frame_header(1, blob)
        self.assertEqual(header[:3], b'!U1')
        self.assertEqual(struct.unpack('<II', header[3:]), (WEIGHT_BYTES, zlib.crc32(blob)))
        for slot, data, kind in ((2, blob, 'U'), (0, b'a', 'U'), (0, blob, 'z')):
            with self.assertRaises(ValueError):
                frame_header(slot, data, kind)

    def test_metadata_defaults_and_optional_fields(self):
        self.assertEqual(decode_metadata(encode_metadata()), dict(name=None, sha256=None, loudness=None, balance_db=None))
        value = dict(name='quoted "capture"', sha256='ab'*32, loudness=-18.5, balance_db=3)
        self.assertEqual(decode_metadata(encode_metadata(**value)), value)
        for kw in (dict(name='x'*33), dict(name='a\n'), dict(name='é'), dict(sha256='ab'),
                   dict(loudness=float('nan')), dict(balance_db=16)):
            with self.assertRaises((ValueError, UnicodeError)):
                encode_metadata(**kw)

    def test_model_conversion_and_specific_rejections(self):
        blob, meta, source = convert_model(json.dumps(a2_model()).encode())
        self.assertEqual(len(blob), WEIGHT_BYTES)
        self.assertEqual(decode_metadata(meta)['balance_db'], None)
        self.assertEqual(source['weights'], 1871)
        with self.assertRaisesRegex(ValueError, 'not supported in real time'):
            convert_model(json.dumps(a2_model(8)).encode())
        lite = a2_model(); del lite['sample_rate']
        mixed = {'architecture':'SlimmableContainer', 'sample_rate':48000,
                 'metadata':{'name':'Container capture'},
                 'config':{'submodels':[{'model':lite}, {'model':a2_model(8)}]}}
        packed, metadata, source = convert_model(json.dumps(mixed).encode())
        self.assertEqual(len(packed), WEIGHT_BYTES)
        self.assertEqual(decode_metadata(metadata)['name'], 'Container capture')
        self.assertIn('submodels[0]', source['submodel'])
        full_only = {'architecture':'SlimmableContainer', 'config':{'submodels':[{'model':a2_model(8)}]}}
        with self.assertRaisesRegex(ValueError, 'not supported in real time'):
            convert_model(json.dumps(full_only).encode())
        bad = a2_model(); bad['sample_rate'] = 44100
        with self.assertRaisesRegex(ValueError, '48 kHz'):
            convert_model(json.dumps(bad).encode())
        for number in (float('nan'), 1e39):
            bad = a2_model(); bad['weights'][0] = number
            with self.assertRaises(ValueError):
                convert_model(json.dumps(bad).encode())

    def test_reply_decoders(self):
        self.assertEqual(parse_upload('UPLOAD slot=1 kind=U ok crc=abcdef01')['crc'], 0xabcdef01)
        self.assertEqual(parse_slot('A2SLOT {"slot":0,"valid":false,"active":false}')['slot'], 0)
        for text in ('UPLOAD slot=0', 'not a frame'):
            with self.assertRaises(ValueError):
                parse_upload(text)


class ClientTest(unittest.TestCase):
    class Port:
        def __init__(self, lines):
            self.lines = iter(lines); self.writes = []
        def reset_input_buffer(self):
            pass
        def readline(self):
            return next(self.lines, b'')
        def write(self, data):
            self.writes.append(data); return len(data)

    def test_fragmented_reply_and_exact_packet(self):
        blob = bytes(WEIGHT_BYTES)
        port = self.Port([b'UPLOAD slot=0 kind=U re', b'ady crc=00000000\r\n',
                          f'UPLOAD slot=0 kind=U ok crc={zlib.crc32(blob):08x}\r\n'.encode()])
        client = CaptureClient(port); client.runtime_verified = True
        client.frame(0, blob)
        self.assertEqual(b''.join(port.writes), frame_header(0, blob) + blob)

    def test_wrong_firmware_never_gets_a_binary_upload_header(self):
        port = self.Port([b'[a old diagnostic firmware]\r\n'])
        client = CaptureClient(port)
        with patch('capture_upload.time.monotonic', side_effect=[0, 0.1, 9]):
            with self.assertRaisesRegex(ValueError, 'Runtime capture slots not detected'):
                client.frame(0, bytes(WEIGHT_BYTES))
        self.assertEqual(port.writes, [b'!sULS'])

    def test_header_rejection_sends_no_payload(self):
        blob = bytes(WEIGHT_BYTES)
        port = self.Port([b'UPLOAD slot=0 kind=U length crc=00000000\r\n'])
        client = CaptureClient(port); client.runtime_verified = True
        with self.assertRaisesRegex(ValueError, 'length'):
            client.frame(0, blob)
        self.assertEqual(port.writes, [frame_header(0, blob)])


class CReceiverTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        library = Path(cls.temp.name) / 'upload.so'
        subprocess.run(['cc','-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',
                        '-I',str(ROOT/'fw/dsp'),str(Path(__file__).with_name('a2_upload_host.c')),
                        '-o',str(library)],check=True)
        cls.c = ctypes.CDLL(str(library))
        cls.c.crc.restype = ctypes.c_uint
        cls.c.weight.restype = ctypes.c_float

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.c.reset_store()
        self.blob = struct.pack('<1871f', *([0.25]*1871))

    def receive(self, slot=0, blob=None, kind='U', bad_crc=False):
        blob = self.blob if blob is None else blob
        header = bytearray(frame_header(slot, blob, kind)[2:])
        if bad_crc:
            header[-1] ^= 1
        self.c.begin_frame(ord(kind),100)
        replies = [self.c.feed_byte(byte,101) for byte in header]
        self.assertEqual(replies[-1],1) # READY
        replies = [self.c.feed_byte(byte,102) for byte in blob]
        return replies[-1]

    def test_atomic_staging_commit_and_pointer_reuse(self):
        self.assertEqual(self.receive(),2)
        self.assertFalse(self.c.valid(0))
        self.assertTrue(self.c.commit(0))
        self.assertEqual(self.c.crc(0),zlib.crc32(self.blob))
        self.assertEqual(self.c.weight(0,0),0.25)
        self.assertEqual(self.receive(1),2); self.assertTrue(self.c.commit(1))
        new = struct.pack('<1871f', *([0.5]*1871))
        for _ in range(8):
            self.assertEqual(self.receive(blob=new),2)
            self.assertEqual(self.c.weight(0,0),0.25 if _==0 else 0.5)
            self.assertTrue(self.c.commit(0)); self.assertTrue(self.c.buffers_distinct())
            self.assertEqual(self.c.weight(1,0),0.25)

    def test_bad_crc_nan_short_disconnect_leave_live_unchanged(self):
        self.receive(); self.c.commit(0)
        self.assertEqual(self.receive(bad_crc=True),5)
        self.assertFalse(self.c.commit(0))
        bad = struct.pack('<f',float('nan')) + self.blob[4:]
        self.assertEqual(self.receive(blob=bad),6)
        self.assertFalse(self.c.commit(0))
        self.c.begin_frame(ord('U'),100)
        for byte in frame_header(0,self.blob)[2:] + self.blob[:100]:
            self.c.feed_byte(byte,101)
        self.assertEqual(self.c.tick(2200,1),8)
        self.assertFalse(self.c.commit(0))
        self.c.begin_frame(ord('U'),100)
        self.assertEqual(self.c.tick(101,0),9)
        self.assertEqual(self.c.weight(0,0),0.25)
        self.assertEqual(self.c.crc(0),zlib.crc32(self.blob))

    def test_embedded_command_bytes_are_data(self):
        # Printable bytes in float mantissas include console commands and delimiters.
        blob = (b'!q!O' * 1871)
        self.assertEqual(self.receive(blob=blob),2)
        self.assertTrue(self.c.commit(0))
        self.assertEqual(self.c.crc(0),zlib.crc32(blob))

    def test_wrong_length_slot_and_metadata_rejected(self):
        for header, want in ((b'0'+struct.pack('<II',0xffffffff,0),3),
                             (b'9'+struct.pack('<II',WEIGHT_BYTES,0),4)):
            self.c.begin_frame(ord('U'),0)
            replies = [self.c.feed_byte(byte,1) for byte in header]
            self.assertEqual(replies[-1],want)
        self.receive()
        self.assertEqual(self.receive(blob=bytes(72),kind='u'),7)
        self.assertFalse(self.c.commit(0))

    def test_optional_metadata_edit_and_remove(self):
        self.receive()
        self.assertEqual(self.receive(blob=encode_metadata(balance_db=3),kind='u'),2)
        self.assertTrue(self.c.commit(0)); self.assertEqual(self.c.balance(0),3)
        self.assertEqual(self.c.flags(0),8)
        self.assertEqual(self.receive(blob=encode_metadata(),kind='u'),2)
        self.assertTrue(self.c.edit(0)); self.assertEqual(self.c.balance(0),0)
        self.assertTrue(self.c.remove_slot(0)); self.assertFalse(self.c.valid(0))
        self.assertFalse(self.c.edit(0)); self.assertTrue(self.c.buffers_distinct())


if __name__ == '__main__':
    unittest.main()
