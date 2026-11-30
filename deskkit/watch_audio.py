#!/usr/bin/env python3
"""Log unattended idle audio continuity; detects resets/errors, not analog quality."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path
import re
import time


def main():
    import serial
    import desk_load as loader
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds',type=float,default=1800)
    parser.add_argument('--output-dir',type=Path,required=True)
    args=parser.parse_args();args.output_dir.mkdir(parents=True,exist_ok=False)
    started=time.monotonic();last_seen=started;last_frame=None;first_frame=None
    last_uptime=None;first_uptime=None;status_count=0;meta_count=0;failure=None
    pending_frame=None;first_timed_pair=None;last_timed_pair=None
    summary={'started_at_utc':datetime.now(timezone.utc).isoformat(),
             'test':'idle transport continuity; no physical power-cycle/listening test',
             'target_seconds':args.seconds}
    try:
        with serial.Serial(loader.port_for(0xcafe),115200,timeout=0.2) as s, (args.output_dir/'status.log').open('w') as log:
            s.dtr=True;loader.read_for(s,0.6)
            s.write(b'!z090!l-12!v18!O1')
            next_progress=started+60
            while time.monotonic()-started<args.seconds:
                line=s.readline().decode('ascii',errors='replace').strip()
                if line:
                    log.write(line+'\n');log.flush()
                    if line.startswith('[a '):
                        if not all(x in line for x in ('txfse=0','out=ON','route=1','gain=-12dB','err rx=0 tx=0','pat=1111','tone=0')):
                            raise ValueError('Audio state/error changed: '+line)
                        frame=int(re.search(r'frames=(\d+)',line)[1])
                        if last_frame is not None and frame<=last_frame:raise ValueError('Frames stopped/reset')
                        first_frame=frame if first_frame is None else first_frame
                        last_frame=frame;status_count+=1;last_seen=time.monotonic()
                        pending_frame=frame
                    elif line.startswith('AUDIO '):
                        if not all(x in line for x in ('ready=1 i2cerr=0','volume_reg=18','timeout_ms=5400000','clips=0')):
                            raise ValueError('Initialization/volume/clip state changed: '+line)
                        uptime=int(re.search(r'uptime_ms=(\d+)',line)[1])
                        if last_uptime is not None and uptime<=last_uptime:raise ValueError('Firmware uptime stopped/reset')
                        first_uptime=uptime if first_uptime is None else first_uptime
                        last_uptime=uptime;meta_count+=1
                        if pending_frame is not None:
                            pair=(pending_frame,uptime)
                            if first_timed_pair is None:first_timed_pair=pair
                            last_timed_pair=pair;pending_frame=None
                if time.monotonic()-last_seen>5:raise ValueError('No advancing audio status for 5 seconds')
                if time.monotonic()>=next_progress:
                    print(f'Idle monitor {int(time.monotonic()-started)}s: {status_count} advancing statuses, no reported errors',flush=True)
                    next_progress+=60
        if status_count<max(2,args.seconds*1.5) or meta_count<max(2,args.seconds*1.5):
            raise ValueError('Insufficient continuous status samples')
        if time.monotonic()-last_seen>5:raise ValueError('Status stopped near end of run')
    except Exception as error:
        failure=str(error)
    summary.update({'elapsed_seconds':round(time.monotonic()-started,3),'status_count':status_count,
                    'metadata_count':meta_count,'first_frame':first_frame,'last_frame':last_frame,
                    'first_uptime_ms':first_uptime,'last_uptime_ms':last_uptime,'failure':failure,'passed':failure is None})
    if failure is None and first_timed_pair and last_timed_pair and last_timed_pair[1]>first_timed_pair[1]:
        summary['first_timed_pair']=first_timed_pair;summary['last_timed_pair']=last_timed_pair
        summary['observed_frame_rate_hz']=(last_timed_pair[0]-first_timed_pair[0])/((last_timed_pair[1]-first_timed_pair[1])/1000)
    (args.output_dir/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    print(json.dumps(summary,indent=2),flush=True)
    if failure:raise SystemExit(1)


if __name__=='__main__':main()
