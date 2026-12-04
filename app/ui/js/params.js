// Parameter metadata for the editor (registry in app/core/src/params.rs, fw/dsp/pedal_params.h).
// min/max/step/def are in display units (dB, s, Hz ...); fmt turns a value into text.
const dB = (v) => `${v > 0 ? '+' : ''}${(+v).toFixed(1)} dB`;
const dB0 = (v) => `${v > 0 ? '+' : ''}${Math.round(v)} dB`;

export const P = {
  out_level: { label: 'Pedal output', min: 0, max: 18, step: 0.5, def: 0, fmt: dB, help: 'Saved with the pedal. 0 dB = native level; +18 dB = line level (effects loops, line inputs)' },
  gate_on: { def: 0 },
  gate_threshold: { label: 'Threshold', min: -90, max: -20, step: 1, def: -60, fmt: dB0, help: 'Below this level the gate closes' },
  gate_range: { label: 'Range', min: -80, max: -6, step: 1, def: -40, fmt: dB0, help: 'How far it turns the noise down when closed' },
  comp_on: { def: 0 },
  comp_threshold: { label: 'Threshold', min: -60, max: 0, step: 1, def: -24, fmt: dB0, help: 'Level where squashing starts' },
  comp_ratio: { label: 'Ratio', min: 1, max: 20, step: 1, def: 4, fmt: (v) => `${Math.round(v)}:1`, help: 'How hard it squashes above the threshold' },
  comp_makeup: { label: 'Makeup', min: 0, max: 24, step: 1, def: 0, fmt: dB0, help: 'Gain after the compressor' },
  rev_on: { def: 0 },
  rev_mix: { label: 'Mix', min: -40, max: 0, step: 1, def: -12, fmt: dB0, help: 'Reverb level against the dry sound' },
  rev_decay: { label: 'Decay', min: 0.2, max: 10, step: 0.1, def: 1.8, fmt: (v) => `${(+v).toFixed(1)} s`, help: 'How long the tail rings' },
  rev_tone: { label: 'Tone', min: 1, max: 20, step: 1, def: 6, fmt: (v) => `${Math.round(v)} kHz`, help: 'Brightness of the tail' },
  rev_predelay: { label: 'Pre-delay', min: 0, max: 39, step: 1, def: 10, fmt: (v) => `${Math.round(v)} ms`, help: 'Gap before the reverb starts' },
  rev_mod: { label: 'Mod', min: 0, max: 100, step: 1, def: 30, fmt: (v) => `${Math.round(v)} %`, help: 'Chorus-like movement in the tail' },
  rev_mod_rate: { label: 'Mod rate', min: 0.1, max: 3, step: 0.1, def: 1.0, fmt: (v) => `${(+v).toFixed(1)}×`, help: 'Speed of the movement' },
  rev_low: { label: 'Low decay', min: 0.5, max: 2, step: 0.1, def: 1.0, fmt: (v) => `${(+v).toFixed(1)}×`, help: 'Bass tail length against the rest' },
  eq_on: { def: 0 },
  eq_position: { def: 1 },
  eq_lowcut_on: { def: 0 },
  eq_lowcut_hz: { label: 'Low cut', min: 20, max: 300, step: 1, def: 80, fmt: (v) => `${Math.round(v)} Hz` },
  eq_highcut_on: { def: 0 },
  eq_highcut: { label: 'High cut', min: 2, max: 20, step: 0.1, def: 8, fmt: (v) => `${(+v).toFixed(1)} kHz` },
  ir_on: { def: 0 },
  ir_mix: { label: 'Mix', min: 0, max: 100, step: 1, def: 100, fmt: (v) => `${Math.round(v)} %`, help: '100 % = cab only; lower blends in the amp without a cab' },
  ir_a_level: { label: 'Level', min: -24, max: 12, step: 0.1, def: 0, fmt: dB },
  ir_b_level: { label: 'Level', min: -24, max: 12, step: 0.1, def: 0, fmt: dB },
};
export const EQ_BANDS = ['eq_31', 'eq_62', 'eq_125', 'eq_250', 'eq_500', 'eq_1k', 'eq_2k', 'eq_4k', 'eq_8k', 'eq_16k'];
export const EQ_HZ = [31.25, 62.5, 125, 250, 500, 1000, 2000, 4000, 8000, 16000];
export const EQ_LABEL = ['31', '62', '125', '250', '500', '1k', '2k', '4k', '8k', '16k'];
for (const b of EQ_BANDS) P[b] = { label: b.slice(3), min: -12, max: 12, step: 0.1, def: 0, fmt: dB };

// amp settings (per capture, set_amp): input = drive, output = level
export const AMP = {
  input_db: { label: 'Drive', min: -24, max: 24, step: 0.1, def: 0, fmt: dB, reg: 'drive', help: 'Gain into the amp' },
  output_db: { label: 'Level', min: -24, max: 24, step: 0.1, def: 0, fmt: dB, reg: 'level', help: 'Amp volume' },
  bass_db: { label: 'Bass', min: -12, max: 12, step: 0.1, def: 0, fmt: dB, reg: 'bass', help: 'Low shelf after the amp' },
  treble_db: { label: 'Treble', min: -12, max: 12, step: 0.1, def: 0, fmt: dB, reg: 'treble', help: 'High shelf after the amp' },
};
export const OUTPUT = { label: 'Output', min: -40, max: 6, step: 0.5, def: 0, fmt: dB };

export function snap(meta, v) {
  const s = meta.step || 1;
  v = Math.min(meta.max, Math.max(meta.min, Math.round(v / s) * s));
  return +v.toFixed(s < 1 ? 1 : 0);
}
export { dB, dB0 };
