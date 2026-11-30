#!/usr/bin/env python3
"""Add/edit/select/remove RAM A2-Lite captures over USB; power cycling clears slots.

add model.nam --slot 0      upload, verify and commit (no sound if not already playing)
switch --slot 0             select mono in muted measure mode
switch --slot 0 --listen    attended: 48 kHz, ADC, -18 dB, enable model audio
pair [--listen]            slots 0/1 as left/right, native or optional slot balance
edit --slot 0 --name NAME  replace optional metadata; retain other fields
remove --slot 0 / list     remove or inspect captures
"""
import argparse
from pathlib import Path
import time
import sys
import zlib

from capture_protocol import (convert_model, encode_metadata, frame_header, parse_slot,
                              parse_upload, slot_number)


class CaptureClient:
    def __init__(self, serial_port, log=None):
        self.serial = serial_port
        self.log = log or (lambda line: None)
        self.pending = b''
        self.runtime_verified = False

    def ensure_runtime(self):
        if not self.runtime_verified:
            try:
                self.slots()
            except TimeoutError as error:
                raise ValueError('Runtime capture slots not detected; load the runtime A2 firmware before uploading') from error

    def wait(self, predicate, seconds=8):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            part = self.serial.readline()
            self.pending += part
            if not self.pending.endswith(b'\n'):
                continue
            line = self.pending.decode('ascii', errors='replace').strip()
            self.pending = b''
            if not line:
                continue
            self.log(line)
            if predicate(line):
                return line
        raise TimeoutError('pedal did not acknowledge runtime-slot command')

    def frame(self, slot, payload, kind='U'):
        self.ensure_runtime()  # old diagnostic firmware assigns U/u to rail experiments
        header = frame_header(slot, payload, kind)
        if self.serial.write(header) != len(header):
            raise IOError('short serial header write; upload will time out')

        def reply():
            line = self.wait(lambda x: x.startswith(f'UPLOAD slot={slot} kind={kind} ')
                             or x.startswith('UPLOAD slot=255 '))
            return parse_upload(line)

        ready = reply()
        if ready['verdict'] != 'ready':
            raise ValueError('upload header rejected: ' + ready['verdict'])
        for offset in range(0, len(payload), 256):
            chunk = payload[offset:offset + 256]
            if self.serial.write(chunk) != len(chunk):
                raise IOError('short serial write; upload will time out without changing live slots')
        result = reply()
        if result['verdict'] != 'ok':
            raise ValueError('upload rejected: ' + result['verdict'])
        if result['crc'] != zlib.crc32(payload):
            raise ValueError('pedal acknowledged a different CRC')
        return result

    def action(self, slot, action):
        slot_number(slot)
        self.ensure_runtime()
        self.serial.write(f'!sU{slot}{action}'.encode())
        line = self.wait(lambda x: x.startswith(f'SLOT slot={slot} action={action} '))
        if not line.endswith(' ok'):
            raise ValueError('slot action rejected: ' + line)
        return line

    def add(self, slot, blob, metadata):
        self.frame(slot, blob)
        self.frame(slot, metadata, 'u')
        return self.action(slot, 'A')

    def slots(self):
        self.serial.reset_input_buffer()
        self.pending = b''
        self.serial.write(b'!sULS')
        found = {}
        for _ in range(4):
            line = self.wait(lambda x: x.startswith('A2SLOT '))
            value = parse_slot(line)
            found[value['slot']] = value
            if len(found) == 2:
                self.runtime_verified = True
                return [found[i] for i in range(2)]
        raise ValueError('incomplete runtime-slot listing')

    def switch(self, slot=None, listen=False):
        slots = self.slots()
        required = [slot] if slot is not None else [0, 1]
        if any(not slots[s]['valid'] for s in required):
            raise ValueError('cannot select an empty slot')
        # Explicit attended flag is required to enable DAC output. No auto normalization.
        self.serial.write(b'!O0!~48!l-18')
        self.wait(lambda x: x.startswith('DSP rate=48000 ') and 'mode=dry' in x)
        if slot is not None:
            self.action(slot, 'S')
        token = ('L' if listen else 'N') if slot is not None else ('S' if listen else 'M')
        self.serial.write(f'!sA2{token}!r0!m1'.encode())
        if listen:
            self.serial.write(b'!O1')
        return self.wait(lambda x: x.startswith('DSP rate=48000 ') and 'proc=nam+0dB' in x
                         and f'dac={int(listen)}' in x)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--port', help='otherwise discover the CFW USB console')
    sub = parser.add_subparsers(dest='command', required=True)
    add = sub.add_parser('add', help='add or replace a capture; active slots restart atomically')
    add.add_argument('model', type=Path)
    add.add_argument('--slot', type=int, choices=(0, 1), required=True)
    add.add_argument('--name')
    add.add_argument('--balance-db', type=int, choices=range(16))
    edit = sub.add_parser('edit', help='update supplied optional fields; --native clears all optional fields')
    edit.add_argument('--slot', type=int, choices=(0, 1), required=True)
    edit.add_argument('--name')
    edit.add_argument('--balance-db', type=int, choices=range(16))
    edit.add_argument('--native', action='store_true')
    switch = sub.add_parser('switch')
    switch.add_argument('--slot', type=int, choices=(0, 1), required=True)
    switch.add_argument('--listen', action='store_true', help='attended only: enable model audio at -18 dB')
    pair = sub.add_parser('pair')
    pair.add_argument('--listen', action='store_true')
    remove = sub.add_parser('remove')
    remove.add_argument('--slot', type=int, choices=(0, 1), required=True)
    sub.add_parser('list')
    args = parser.parse_args()
    # Parse/reject model files before opening the pedal or changing audio state.
    if args.command == 'add':
        blob, metadata, provenance = convert_model(args.model.read_bytes(), args.model.stem, args.name, args.balance_db)
    import serial
    import desk_load
    port = args.port or desk_load.port_for(0xcafe)
    if not port:
        parser.error('runtime A2 firmware not found; load the --dsp-a2 image first')
    with serial.Serial(port, 115200, timeout=0.1, write_timeout=5) as connection:
        connection.dtr = True
        client = CaptureClient(connection)
        if args.command == 'add':
            print(client.add(args.slot, blob, metadata))
            print(f'{provenance["name"]}: {provenance["weights"]} weights, SHA256 {provenance["source_sha256"]}')
        elif args.command == 'edit':
            old = client.slots()[args.slot]
            if not old['valid']:
                parser.error('cannot edit an empty slot')
            values = {} if args.native else dict(name=old['name'] if old['flags'] & 1 else None,
                sha256=old['sha256'] if old['flags'] & 2 else None,
                loudness=old['loudness_milli']/1000 if old['flags'] & 4 else None,
                balance_db=old['balance_db'] if old['flags'] & 8 else None)
            if args.name is not None:
                values['name'] = args.name
            if args.balance_db is not None:
                values['balance_db'] = args.balance_db
            client.frame(args.slot, encode_metadata(**values), 'u')
            print(client.action(args.slot, 'E'))
        elif args.command in ('switch', 'pair'):
            print(client.switch(args.slot if args.command == 'switch' else None, args.listen))
        elif args.command == 'remove':
            print(client.action(args.slot, 'X'))
        for value in client.slots():
            print(value)
        print('RAM slots only: power cycling or reloading firmware clears captures.')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, TimeoutError, OSError) as error:
        print('Capture operation failed: '+str(error), file=sys.stderr)
        raise SystemExit(1)
