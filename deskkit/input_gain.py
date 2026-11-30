#!/usr/bin/env python3
"""Set AK4619 ADC1-left analog gain without reloading RAM captures.

Only datasheet gain steps are accepted. Other channels/settings are preserved.
Output is muted before a change and remains muted unless --listen is supplied.
This sets ADC headroom, not an absolute NAM input calibration in dBu.
"""
import argparse
import time


def gain_register(db, old):
    if db not in range(-6, 28, 3):
        raise ValueError('input gain must be -6..27 dB in 3 dB steps')
    return (((db + 6) // 3) << 4) | (old & 15)


def codec_map(line):
    fields = line.split()
    if len(fields) != 22 or fields[0] != 'CODEC':
        raise ValueError('incomplete codec map')
    registers = [int(value, 16) for value in fields[1:]]
    if any(not 0 <= value <= 255 for value in registers):
        raise ValueError('invalid codec byte')
    return registers


def wait_line(connection, predicate, seconds=4):
    end = time.monotonic() + seconds
    pending = b''
    while time.monotonic() < end:
        pending += connection.readline()
        if not pending.endswith(b'\n'):
            continue
        line = pending.decode('ascii', errors='replace').strip()
        pending = b''
        if predicate(line):
            return line
    raise TimeoutError('pedal did not acknowledge gain/readback command; output may be muted')


def read_codec(connection):
    connection.reset_input_buffer()
    connection.write(b'!Q')
    return codec_map(wait_line(connection, lambda line: line.startswith('CODEC ')))


def set_gain(connection, db, listen=False):
    gain_register(db, 0)  # reject unsupported steps before any command
    old = read_codec(connection)
    if old[0] != 0x37 or old[1:4] != [0xfd, 0x1c, 0] or old[11] != 0:
        raise ValueError('expected verified TDM/48-or-44.1 kHz/input profile; gain unchanged')
    if old[4] >> 4 > 11 or old[4] & 15 > 11:
        raise ValueError('codec currently reports an undefined input gain')
    target = gain_register(db, old[4])
    connection.reset_input_buffer()
    connection.write(b'!O0')
    wait_line(connection, lambda line: line.startswith('[a ') and 'out=muted' in line)
    try:
        connection.write(f'!W04{target:02x}'.encode('ascii'))
        time.sleep(0.25)
        current = read_codec(connection)
        expected = old.copy()
        expected[4] = target
        if current != expected:
            raise ValueError('codec readback mismatch; rollback requested, output muted')
    except Exception:
        connection.write(f'!O0!W04{old[4]:02x}'.encode('ascii'))
        raise
    if listen:
        connection.write(b'!O1')
        wait_line(connection, lambda line: line.startswith('[a ') and 'out=ON' in line)
    return current


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--gain-db', type=int, choices=range(-6, 28, 3), required=True)
    parser.add_argument('--listen', action='store_true', help='enable output after verified change (attended)')
    args = parser.parse_args()
    import serial
    import desk_load
    port = desk_load.port_for(0xcafe)
    if not port:
        parser.error('CFW console not found')
    with serial.Serial(port, 115200, timeout=0.1, write_timeout=5) as connection:
        connection.dtr = True
        registers = set_gain(connection, args.gain_db, args.listen)
    print(f'ADC1-left analog gain={args.gain_db:+d} dB; register 04={registers[4]:02x}; '
          f'output={"ON" if args.listen else "muted"}; RAM captures retained')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, TimeoutError, OSError) as error:
        raise SystemExit('Input gain failed: ' + str(error))
