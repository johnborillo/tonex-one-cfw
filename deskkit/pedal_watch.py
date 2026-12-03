"""Read-only watcher: polls !sCTS, logs changes of freeze/layer/mode/bypass/amp settings,
every PS (save) line, and reconnects across power cycles. Sends only sCTS, sPRM and Q."""
import re, sys, time, serial
from serial.tools import list_ports
minutes = float(sys.argv[1]) if len(sys.argv) > 1 else 30
log = open(sys.argv[2] if len(sys.argv) > 2 else 'pedal_watch.log', 'a', buffering=1)
def out(s): log.write(time.strftime('%H:%M:%S ') + s + '\n')
KEYS = ('layer', 'ampA', 'ampB', 'mode', 'bypass', 'frozen', 'on')
end = time.monotonic() + minutes * 60; last = None; s = None
out(f'watch start {minutes} min')
while time.monotonic() < end:
    try:
        if s is None:
            port = next((p.device for p in list_ports.comports() if p.vid == 0xcafe and p.pid == 0x4007), None)
            if not port: time.sleep(0.5); continue
            s = serial.Serial(port, 115200, timeout=0.05); s.dtr = True
            out('connected ' + port); s.write(b'!Q'); time.sleep(0.05); s.write(b'!sPRM'); t_q = 0
        s.write(b'!sCTS'); t = time.monotonic() + 0.3
        while time.monotonic() < t:
            l = s.readline().decode('ascii', 'replace').strip()
            if not l: continue
            if l.startswith('CTL '):
                f = dict(re.findall(r'(\w+)=(\S+)', l)); key = tuple(f.get(k) for k in KEYS)
                if key != last: out(l); last = key
            elif l.startswith(('PS ', 'SEL ', 'PRM', 'BTN', 'FS', 'LED')) or 'save' in l.lower():
                out(l)
            elif l.startswith('AUDIO '):
                m = re.search(r'uptime_ms=(\d+)', l)
                if m and t_q == 0: out('uptime_ms=' + m.group(1)); t_q = 1
    except (serial.SerialException, OSError) as e:
        out('disconnected: ' + str(e)[:80]); last = None
        try: s.close()
        except Exception: pass
        s = None; time.sleep(0.5)
out('watch end')
