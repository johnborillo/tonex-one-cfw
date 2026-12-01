#!/usr/bin/env python3
"""Build and run the A2 kernel on QEMU's Cortex-M7 (mps2-an500), bit-exact checks and
instruction counts per kernel option mask.

  python3 tools/qemu_a2/run.py --opts 0 5 7      # each mask: output hash + kernel instructions/block
Outputs of all masks must be bit-identical (the script fails otherwise).
"""
import argparse, hashlib, json, os, random, struct, subprocess, sys, tempfile
from pathlib import Path
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CFLAGS = ['-mcpu=cortex-m7', '-mthumb', '-mfpu=fpv5-d16', '-mfloat-abi=hard', '-Os', '-ffunction-sections',
          '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-nostartfiles', '-specs=nano.specs', '-specs=nosys.specs']

def weights_from_nam(path):
    """Exactly the bytes the app uploads to the pedal for this capture."""
    sys.path.insert(0, str(ROOT / 'deskkit'))
    from capture_protocol import convert_model
    return convert_model(Path(path).read_bytes(), 'capture')[0]

def random_weights(seed, count=1871):
    """A2-Lite-sized weights, small enough to stay stable (exactness, not sound)."""
    r = random.Random(seed)
    w = [r.gauss(0, 0.25) for _ in range(count)]
    w[-1] = 1.0                                                    # head_scale
    return struct.pack(f'<{count}f', *w)

def make_input(frames, seed=1):
    r = random.Random(seed); out = []
    for i in range(frames):
        seg = (i // 4800) % 4
        if seg == 0: v = r.uniform(-1, 1) * 0.5                       # noise
        elif seg == 1: v = 0.8 * __import__('math').sin(i * 0.0412)     # loud sine
        elif seg == 2: v = 0.0                                           # silence
        else: v = r.uniform(-1, 1) * (1.0 if i % 997 < 30 else 0.01)     # bursts
        out.append(v)
    return struct.pack(f'<{frames}f', *out)

def build(out_elf, defines=()):
    src = [HERE / 'start.c', HERE / 'main.c']
    cmd = ['arm-none-eabi-gcc', *CFLAGS, *[f'-D{d}' for d in defines], '-I', str(ROOT / 'fw/dsp'),
           '-T', str(HERE / 'link.ld'), *map(str, src), '-o', str(out_elf)]
    subprocess.run(cmd, check=True)

def hot_range(elf):
    nm = subprocess.run(['arm-none-eabi-nm', '-S', str(elf)], capture_output=True, text=True, check=True).stdout
    for line in nm.splitlines():
        p = line.split()
        if len(p) == 4 and p[3] == 'nam_a2_block_hot':
            a, s = int(p[0], 16), int(p[1], 16); return a, a + s
    raise SystemExit('nam_a2_block_hot not found')

def run(elf, workdir, opts, plugin=None, varied=False):
    env = dict(os.environ)
    cmd = ['qemu-system-arm', '-M', 'mps2-an500', '-cpu', 'cortex-m7', '-nographic', '-monitor', 'none',
           '-semihosting-config', f'enable=on,target=native,arg=harness,arg={opts}' + (',arg=v' if varied else ''), '-kernel', str(elf)]
    if plugin:
        env['ICOUNT_OUT'] = str(Path(workdir) / f'icount-{opts}.txt'); cmd[1:1] = ['-plugin', plugin]
    r = subprocess.run(cmd, cwd=workdir, capture_output=True, text=True, timeout=1800, env=env)
    if r.returncode: raise SystemExit(f'qemu failed ({r.returncode}): {r.stdout}{r.stderr}')
    info = dict(l.split('=', 1) for l in (r.stdout + r.stderr).split() if '=' in l)
    if 'calls' not in info: raise SystemExit(f'harness did not finish: {r.stdout}{r.stderr}')
    return (Path(workdir) / 'out.bin').read_bytes(), info

def hot_insns(path, lo, hi):
    total = 0
    for line in Path(path).read_text().split('\n'):
        if not line: continue
        pc, n, ex = line.split(); pc = int(pc, 16)
        if lo <= pc < hi: total += int(n) * int(ex)
    return total

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--opts', type=int, nargs='+', default=[0])
    ap.add_argument('--frames', type=int, default=48000)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--nam', type=Path, help='A2 .nam capture (its A2-Lite weights are used)')
    g.add_argument('--random-weights', type=int, metavar='SEED', help='self-contained random A2-Lite weights')
    ap.add_argument('--plugin', help='icount.so (QEMU TCG plugin) for instruction counts')
    ap.add_argument('--define', action='append', default=[])
    ap.add_argument('--varied', action='store_true', help='also run every mask with block sizes 1..32 (must match)')
    a = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix='qemu-a2-') as w:
        (Path(w) / 'weights.bin').write_bytes(weights_from_nam(a.nam) if a.nam else random_weights(a.random_weights))
        (Path(w) / 'input.bin').write_bytes(make_input(a.frames))
        elf = Path(w) / 'harness.elf'; build(elf, a.define)
        lo, hi = hot_range(elf)
        ref = None; ok = True
        for o in a.opts:
            out, info = run(elf, w, o, a.plugin)
            h = hashlib.sha256(out).hexdigest()[:16]
            line = f'opts={o} frames={info.get("frames")} sha={h}'
            if a.plugin:
                ins = hot_insns(Path(w) / f'icount-{o}.txt', lo, hi)
                line += f' kernel_insns/block={ins / int(info["calls"]):.0f}'
            if a.varied:
                vout, _ = run(elf, w, o, None, True)
                if vout != out:
                    ok = False; line += ' VARIED-BLOCKS MISMATCH'
                else: line += ' varied=same'
            if ref is None: ref = out
            elif out != ref:
                ok = False
                diff = sum(1 for i in range(0, len(out), 4) if out[i:i+4] != ref[i:i+4])
                line += f' MISMATCH ({diff} samples differ)'
            print(line, flush=True)
        print(f'kernel code: {hi - lo} bytes')
        if not ok: sys.exit(1)

if __name__ == '__main__':
    main()
