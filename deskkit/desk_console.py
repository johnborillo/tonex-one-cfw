#!/usr/bin/env python3
"""Portable CDC console; safe explicit audio controls plus diagnostic tokens.

Examples: desk_console.py --gain-db -6 --unmute
          desk_console.py --volume-db -12 --timeout-minutes 90
          desk_console.py Q --seconds 2
Raw tokens get an ! prefix. No flash/EEPROM programming is implemented here.
"""
import argparse
import time


def control_tokens(gain_db=None,volume_db=None,timeout_minutes=None,output=None):
    tokens=[]
    if gain_db is not None:
        if gain_db < -48 or gain_db > 12 or gain_db % 6:
            raise ValueError('sample gain must be -48..+12 dB in 6 dB steps')
        tokens.append(f'l{gain_db:+03d}')
    if volume_db is not None:
        if not -60 <= volume_db <= 0 or volume_db * 2 != int(volume_db * 2):
            raise ValueError('DAC volume must be -60..0 dB in 0.5 dB steps')
        tokens.append(f'v{0x18-int(2*volume_db):02x}')
    if timeout_minutes is not None:
        if not 1 <= timeout_minutes <= 120:
            raise ValueError('timeout must be 1..120 minutes')
        tokens.append(f'z{timeout_minutes:03d}')
    if output is not None:
        tokens.append('O1' if output else 'O0')
    return tokens


def main():
    import serial
    from serial.tools import list_ports
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tokens',nargs='*')
    parser.add_argument('--seconds',type=float,default=2)
    parser.add_argument('--gain-db',type=int)
    parser.add_argument('--volume-db',type=float)
    parser.add_argument('--timeout-minutes',type=int)
    group=parser.add_mutually_exclusive_group()
    group.add_argument('--mute',action='store_const',const=False,dest='output')
    group.add_argument('--unmute',action='store_const',const=True,dest='output')
    group.set_defaults(output=None)
    args=parser.parse_args()
    try:tokens=control_tokens(args.gain_db,args.volume_db,args.timeout_minutes,args.output)+args.tokens
    except ValueError as error:parser.error(str(error))
    port=next((p.device for p in list_ports.comports() if p.vid==0xcafe and p.pid==0x4007),None)
    if not port:parser.error('CFW console not found')
    with serial.Serial(port,115200,timeout=0.1) as s:
        s.dtr=True
        for token in tokens:
            s.write(b'!'+token.lstrip('!').encode('ascii'))
            time.sleep(0.05)
        end=time.monotonic()+args.seconds
        while time.monotonic()<end:
            line=s.readline()
            if line:print(line.decode('ascii',errors='replace').rstrip(),flush=True)


if __name__=='__main__':
    main()
