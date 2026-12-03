#!/usr/bin/env python3
"""Effects on QEMU's Cortex-M7: bit-exact against the x86 build and instructions per 32-frame
stereo block, at the firmware's -Os and with an -O3 wrapper.
    python3 tools/qemu_a2/fx_cost.py reverb [--plugin icount.so]
Effects: reverb, geq, ir, gate, comp, spectrum (the EQ view analyser; see EFFECTS below)."""
import argparse, os, random, struct, subprocess, sys, tempfile
from pathlib import Path
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import run  # noqa: E402

EFFECTS = {
    'reverb': ('#include "reverb.h"\nstatic rv_params P; static rv_state S;\n'
               '#define FX_INIT() do { rv_set(&P, 2.5f, 6000.0f, -8.0f, 15.0f, 48000.0f); rv_reset(&S); } while (0)\n'
               '#define FX_PROCESS(l, r, n) rv_process(&P, &S, l, r, n)\n'),
    'reverb_mod': ('#include "reverb.h"\nstatic rv_params P; static rv_state S;\n'
               '#define FX_INIT() do { rv_set_hall(&P, 2.5f, 6000.0f, -8.0f, 15.0f, 48000.0f, 50.0f, 1.0f, 1.5f); rv_reset(&S); } while (0)\n'
               '#define FX_PROCESS(l, r, n) rv_process(&P, &S, l, r, n)\n'),
    'reverb_wide': ('#define RV_MOD_MAX 48u\n#include "reverb.h"\nstatic rv_params P; static rv_state S;\n'
               '#define FX_INIT() do { rv_set_hall(&P, 2.5f, 6000.0f, -8.0f, 15.0f, 48000.0f, 100.0f, 3.0f, 2.0f); rv_reset(&S); } while (0)\n'
               '#define FX_PROCESS(l, r, n) rv_process(&P, &S, l, r, n)\n'),
    'geq': ('#include "geq.h"\nstatic geq_params P; static geq_state SL, SR;\n'      # worst case: every stage on, stereo (post)
            'static const int16_t G[GEQ_BANDS] = {35, -60, 120, -120, 77, -5, 90, -110, 60, 120};\n'
            '#define FX_INIT() do { geq_set(&P, G, true, 80.0f, true, 6500.0f, 48000.0f); geq_reset(&SL); geq_reset(&SR); } while (0)\n'
            '#define FX_PROCESS(l, r, n) do { geq_process(&P, &SL, l, n); geq_process(&P, &SR, r, n); } while (0)\n'),
    'ir': ('#include "ir_check.h"\nstatic irc_filter H[2]; static irc_state S[2]; static float h[IRC_TAPS];\n'   # 1024 taps, two channels
           '#define FX_INIT() do { ir_check_taps(h, 9u); irc_set(&H[0], h, IRC_TAPS); ir_check_taps(h, 11u); irc_set(&H[1], h, IRC_TAPS - 7u); '
           'irc_reset(&S[0]); irc_reset(&S[1]); } while (0)\n'
           '#define FX_PROCESS(l, r, n) do { irc_process(&H[0], &S[0], l, l, 1.0f, 0.0f); irc_process(&H[1], &S[1], r, r, 0.8f, 0.2f); (void)(n); } while (0)\n'),
    'gate': ('#include "dynamics.h"\nstatic dyn_gate_params P; static dyn_gate_state S;\n'
             '#define FX_INIT() do { dyn_gate_set(&P, -50.0f, 6.0f, 50.0f, 80.0f, -40.0f, 48000.0f); dyn_gate_reset(&S); } while (0)\n'
             '#define FX_PROCESS(l, r, n) dyn_gate_process(&P, &S, l, l, n)\n'),
    'comp': ('#include "dynamics.h"\nstatic dyn_comp_params P; static dyn_comp_state S;\n'
             '#define FX_INIT() do { dyn_comp_set(&P, -24.0f, 4.0f, 6.0f, 5.0f, 120.0f, 6.0f, 48000.0f); dyn_comp_reset(&S); } while (0)\n'
             '#define FX_PROCESS(l, r, n) dyn_comp_process(&P, &S, l, n)\n'),
    'spectrum': ('#include "spectrum.h"\nstatic float RA[SPX_RING], RB[SPX_RING]; static spx_work W; static uint32_t E; static uint8_t BA[SPX_BINS], BB[SPX_BINS];\n'
                 # the EQ view analyser (not audio): taps fed per block, a frame every 2048 samples; the frame's bytes
                 # (FNV-1a hash + bins packed 3 per float) replace that block's output, so x86 vs M7 compares them
                 'static void spx_pack(float *l, float *r) { uint32_t h = 2166136261u; for (unsigned i = 0; i < SPX_BINS; i++) { h = (h ^ BA[i]) * 16777619u; h = (h ^ BB[i]) * 16777619u; }\n'
                 '  l[0] = (float)(h & 0xFFFFu); r[0] = (float)(h >> 16); for (unsigned k = 1; k < 32u; k++) { l[k] = (float)(BA[k - 1u] + 256u * BA[k + 30u] + 65536u * BA[k + 61u]); r[k] = (float)(BB[k - 1u] + 256u * BB[k + 30u] + 65536u * BB[k + 61u]); } }\n'
                 '#define FX_INIT() do { E = 0; } while (0)\n'
                 '#define FX_PROCESS(l, r, n) do { for (unsigned i_ = 0; i_ < (n); i_++) { RA[E & (SPX_RING - 1u)] = (l)[i_]; RB[E & (SPX_RING - 1u)] = (r)[i_]; E++; } '
                 'if (E >= SPX_SPAN && E % 2048u == 0u) { spx_analyse(RA, RB, E, &W, BA, BB); spx_pack(l, r); } } while (0)\n'),
}
X86 = r'''#include <stdio.h>
#include "fx_select.h"
static float in[96000], L[48000], R[48000];
int main(void) { FILE *f = fopen("input.bin", "rb"); size_t n = fread(in, 8, 48000, f) ; fclose(f); n -= n % 32;
  for (size_t k = 0; k < n; k++) { L[k] = in[2*k]; R[k] = in[2*k+1]; }
  FX_INIT(); for (size_t k = 0; k < n; k += 32) { FX_PROCESS(L + k, R + k, 32); }
  for (size_t k = 0; k < n; k++) { in[2*k] = L[k]; in[2*k+1] = R[k]; }
  f = fopen("x86.bin", "wb"); fwrite(in, 8, n, f); fclose(f); return 0; }
'''

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('effect', choices=EFFECTS)
    ap.add_argument('--plugin')
    ap.add_argument('--frames', type=int, default=24000)
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as d:
        D = Path(d)
        (D / 'fx_select.h').write_text(EFFECTS[a.effect])
        r = random.Random(5); xs = []
        for k in range(a.frames):                                  # loud burst, quiet, silence: exercises dynamics
            amp = 0.5 if k < a.frames // 3 else 0.02 if k < 2 * a.frames // 3 else 0.0
            xs += [r.uniform(-amp, amp), r.uniform(-amp, amp)]
        (D / 'input.bin').write_bytes(struct.pack(f'<{len(xs)}f', *xs))
        (D / 'x86.c').write_text(X86)
        subprocess.run(['cc', '-std=gnu11', '-O2', '-ffp-contract=fast', '-mfma', '-I', str(D), '-I', str(ROOT / 'fw/dsp'), '-I', str(ROOT / 'tools/tests'),
                        str(D / 'x86.c'), '-o', str(D / 'x86'), '-lm'], check=True)
        subprocess.run([str(D / 'x86')], cwd=d, check=True)
        ref = (D / 'x86.bin').read_bytes()
        ok = True
        for o3 in (False, True):
            elf = D / 'fx.elf'
            subprocess.run(['arm-none-eabi-gcc', *run.CFLAGS, *(['-O3', '-DFX_O3'] if o3 else []), '-I', str(D), '-I', str(ROOT / 'fw/dsp'), '-I', str(ROOT / 'tools/tests'),
                            '-T', str(HERE / 'link.ld'), str(HERE / 'start.c'), str(HERE / 'fx_main.c'), '-o', str(elf), '-lm'], check=True)
            env = dict(os.environ)
            cmd = ['qemu-system-arm', '-M', 'mps2-an500', '-cpu', 'cortex-m7', '-nographic', '-monitor', 'none',
                   '-semihosting-config', 'enable=on,target=native', '-kernel', str(elf)]
            if a.plugin:
                env['ICOUNT_OUT'] = str(D / 'ic.txt'); cmd[1:1] = ['-plugin', a.plugin]
            res = subprocess.run(cmd, cwd=d, capture_output=True, text=True, env=env, timeout=600)
            calls = int(next(t.split('=')[1] for t in (res.stdout + res.stderr).split() if t.startswith('calls=')))
            out = (D / 'out.bin').read_bytes()
            same = out == ref
            ok &= same
            line = f'{a.effect} {"-O3" if o3 else "-Os"}: bit-identical to x86: {"yes" if same else "NO"}'
            if a.plugin:
                nm = subprocess.run(['arm-none-eabi-nm', '-S', str(elf)], capture_output=True, text=True).stdout
                rng = [(int(x.split()[0], 16), int(x.split()[1], 16)) for x in nm.splitlines()
                       if len(x.split()) == 4 and (x.split()[3] == 'fx_block' or x.split()[3].startswith(('rv_', 'dyn_', 'fx_', 'geq_', 'irc_', 'spx_')))]
                ins = sum(run.hot_insns(D / 'ic.txt', lo, lo + sz) for lo, sz in rng) / calls   # effect code wherever it landed
                line += f', {ins:.0f} instructions per stereo 32-frame block ({ins / 4000:.2f}% of 400k cycles at ~1 IPC)'
            print(line, flush=True)
        sys.exit(0 if ok else 1)

if __name__ == '__main__':
    main()
