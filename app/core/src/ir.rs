//! Cab IRs: WAV -> 48 kHz taps -> NIR1 payload, the upload frame and the bank's IR block
//! (twin of deskkit/ir_files.py; byte-for-byte, see tools/tests/test_app_conformance.py).
//! The float64 arithmetic follows the Python expression by expression (same order, same
//! rounding, Python's compensated sum) so the payloads are identical.
use std::f64::consts::PI;

pub const MAGIC: u32 = 0x3152_494E;
pub const HDR: usize = 40;
pub const MAX_TAPS: usize = 1024;
pub const LIMIT: f64 = 8.0;
pub const BLOCK_MAGIC: u32 = 0x4252_494E;
pub const BLOCK_OFFSET: usize = 0x8000;
pub const BLOCK_HDR: usize = 32;
pub const BLOCK_MAX: usize = 0xE000 - BLOCK_OFFSET;
const RATES: [u32; 4] = [44100, 48000, 88200, 96000];

fn u16le(b: &[u8], o: usize) -> u16 {
    u16::from_le_bytes([b[o], b[o + 1]])
}
fn u32le(b: &[u8], o: usize) -> u32 {
    u32::from_le_bytes([b[o], b[o + 1], b[o + 2], b[o + 3]])
}

/// bytes -> (rate, channels of samples in -1..1)
pub fn read_wav(data: &[u8]) -> Result<(u32, Vec<Vec<f64>>), String> {
    if data.len() < 12 || &data[..4] != b"RIFF" || &data[8..12] != b"WAVE" {
        return Err("not a WAV file".into());
    }
    let (mut fmt, mut body): (Option<&[u8]>, Option<&[u8]>) = (None, None);
    let mut pos = 12usize;
    while pos + 8 <= data.len() {
        let size = u32le(data, pos + 4) as usize;
        let end = (pos + 8).saturating_add(size).min(data.len());
        let chunk = &data[pos + 8..end];
        match &data[pos..pos + 4] {
            b"fmt " => fmt = Some(chunk),
            b"data" => body = Some(chunk),
            _ => {}
        }
        pos = pos.saturating_add(8 + size + (size & 1));
    }
    let (fmt, body) = match (fmt, body) {
        (Some(f), Some(b)) if f.len() >= 16 => (f, b),
        _ => return Err("WAV without fmt/data".into()),
    };
    let mut tag = u16le(fmt, 0);
    let ch = u16le(fmt, 2) as usize;
    let rate = u32le(fmt, 4);
    let align = u16le(fmt, 12) as usize;
    let bits = u16le(fmt, 14);
    if tag == 0xFFFE && fmt.len() >= 26 {
        tag = u16le(fmt, 24);
    }
    if ch != 1 && ch != 2 {
        return Err(format!("{ch} channels: mono or stereo only"));
    }
    if !RATES.contains(&rate) {
        return Err(format!("{rate} Hz: use 44.1, 48, 88.2 or 96 kHz"));
    }
    let width = (bits / 8) as usize;
    if !matches!((tag, bits), (1, 16) | (1, 24) | (1, 32) | (3, 32)) || align != ch * width {
        return Err(format!("unsupported WAV sample format ({bits}-bit, format {tag})"));
    }
    let n = body.len() / align;
    let mut out = vec![vec![0.0f64; n]; ch];
    for i in 0..n {
        for c in 0..ch {
            let p = i * align + c * width;
            let v = if tag == 3 {
                f32::from_le_bytes([body[p], body[p + 1], body[p + 2], body[p + 3]]) as f64
            } else if width == 2 {
                i16::from_le_bytes([body[p], body[p + 1]]) as f64 / 32768.0
            } else if width == 3 {
                let x = (body[p] as i32) | (body[p + 1] as i32) << 8 | ((body[p + 2] as i8) as i32) << 16;
                x as f64 / 8388608.0
            } else {
                i32::from_le_bytes([body[p], body[p + 1], body[p + 2], body[p + 3]]) as f64 / 2147483648.0
            };
            if !v.is_finite() {
                return Err("WAV holds non-finite samples".into());
            }
            out[c][i] = v;
        }
    }
    if n == 0 {
        return Err("WAV holds no samples".into());
    }
    Ok((rate, out))
}

fn bessel_i0(x: f64) -> f64 {
    let (mut s, mut t, mut k) = (1.0f64, 1.0f64, 1i64);
    while t > 1e-12 * s {
        let y = x / (2 * k) as f64;
        t *= y * y;
        s += t;
        k += 1;
    }
    s
}

fn kaiser(half: usize, beta: f64, steps: usize) -> Vec<f64> {
    let i0b = bessel_i0(beta);
    (0..half * steps + 2)
        .map(|j| {
            let r = j as f64 / steps as f64 / half as f64;
            bessel_i0(beta * f64::max(0.0, 1.0 - r * r).sqrt()) / i0b
        })
        .collect()
}

/// Band-limited resampling (Kaiser-windowed sinc), cut-off at the lower Nyquist.
pub fn resample(x: &[f64], rate: u32) -> Vec<f64> {
    let (out_rate, half, beta, steps) = (48000u32, 64usize, 8.6f64, 256usize);
    if rate == out_rate {
        return x.to_vec();
    }
    let ratio = out_rate as f64 / rate as f64;
    let cutoff = f64::min(1.0, ratio);
    let win = kaiser(half, beta, steps);
    let n_out = (x.len() as f64 * ratio).ceil() as usize;
    let mut out = Vec::with_capacity(n_out);
    for m in 0..n_out {
        let t = m as f64 / ratio;
        let c = t.floor() as i64;
        let lo = (c - half as i64 + 1).max(0) as usize;
        let hi = (c + half as i64 + 1).min(x.len() as i64).max(0) as usize;
        let mut acc = 0.0f64;
        for k in lo..hi {
            let d = t - k as f64;
            let u = d.abs() * steps as f64;
            let j = u as usize;
            let w = win[j] + (win[j + 1] - win[j]) * (u - j as f64);
            let s = if d == 0.0 { cutoff } else { (PI * cutoff * d).sin() / (PI * d) };
            acc += x[k] * s * w;
        }
        out.push(acc);
    }
    out
}

fn start(chans: &[Vec<f64>], db: f64) -> Result<usize, String> {
    let peak = chans.iter().flatten().fold(f64::NEG_INFINITY, |m, v| m.max(v.abs()));
    if !(peak > 0.0) {
        return Err("the IR is silent".into());
    }
    let floor = peak * 10f64.powf(db / 20.0);
    Ok(chans.iter().map(|c| c.iter().position(|v| v.abs() >= floor).unwrap_or(c.len())).min().unwrap())
}

/// CPython >= 3.12 `sum()` of floats (Neumaier compensation)
pub fn py_sum(xs: impl Iterator<Item = f64>) -> f64 {
    let (mut f, mut c) = (0.0f64, 0.0f64);
    let mut first = true;
    for x in xs {
        if first {
            f = 0.0 + x;
            first = false;
            continue;
        }
        let t = f + x;
        if f.abs() >= x.abs() {
            c += (f - t) + x;
        } else {
            c += (x - t) + f;
        }
        f = t;
    }
    if c != 0.0 && c.is_finite() {
        f += c;
    }
    f
}

/// -> 1 or 2 channels at 48 kHz, trimmed, at most 1024 taps, fixed energy
pub fn prepare(rate: u32, channels: &[Vec<f64>]) -> Result<Vec<Vec<f64>>, String> {
    let ratio = 48000.0 / rate as f64;
    let s0 = start(channels, -60.0)?;
    let a = s0.saturating_sub(70);
    let b = channels[0].len().min(s0 + (((MAX_TAPS + 16) as f64 / ratio).ceil() as usize) + 70);
    let mut chans: Vec<Vec<f64>> = channels.iter().map(|c| resample(&c[a.min(c.len())..b.min(c.len()).max(a.min(c.len()))], rate)).collect();
    let st = start(&chans, -60.0)?.saturating_sub(2);
    for c in chans.iter_mut() {
        c.drain(..st.min(c.len()));
    }
    if chans[0].len() > MAX_TAPS {
        let fade = 64usize;
        for c in chans.iter_mut() {
            c.truncate(MAX_TAPS);
            for i in 0..fade {
                c[MAX_TAPS - fade + i] *= 0.5 * (1.0 + (PI * (i + 1) as f64 / fade as f64).cos());
            }
        }
    }
    let energy = py_sum(chans.iter().flat_map(|c| c.iter().map(|v| v * v))) / chans.len() as f64;
    let g = 1.0 / energy.sqrt();
    for c in chans.iter_mut() {
        for v in c.iter_mut() {
            *v *= g;
        }
    }
    if chans.iter().flatten().fold(0.0f64, |m, v| m.max(v.abs())) > LIMIT {
        return Err("the IR has an extreme spike after normalising".into());
    }
    Ok(chans)
}

pub fn from_wav(data: &[u8]) -> Result<Vec<Vec<f64>>, String> {
    let (rate, chans) = read_wav(data)?;
    prepare(rate, &chans)
}

/// Python's `name.encode('ascii', errors='replace')[:32]`
fn name_bytes(name: &str) -> Vec<u8> {
    name.chars().map(|c| if c.is_ascii() { c as u8 } else { b'?' }).take(32).collect()
}

pub fn encode(name: &str, chans: &[Vec<f64>]) -> Result<Vec<u8>, String> {
    if !(1..=2).contains(&chans.len()) || chans.iter().any(|c| c.len() != chans[0].len()) || !(1..=MAX_TAPS).contains(&chans[0].len()) {
        return Err("1 or 2 channels of 1..1024 taps".into());
    }
    let raw = name_bytes(name);
    if raw.iter().any(|&b| !(32..=126).contains(&b)) {
        return Err("IR name: printable ASCII only".into());
    }
    let mut out = Vec::with_capacity(HDR + 4 * chans.len() * chans[0].len());
    out.extend_from_slice(&MAGIC.to_le_bytes());
    out.push(chans.len() as u8);
    out.push(0);
    out.extend_from_slice(&(chans[0].len() as u16).to_le_bytes());
    out.extend_from_slice(&raw);
    out.resize(HDR, 0);
    for c in chans {
        for &v in c {
            let f = v as f32;
            if !f.is_finite() || (f as f64).abs() > LIMIT {
                return Err("IR values must be finite and within +-8".into());
            }
            out.extend_from_slice(&f.to_le_bytes());
        }
    }
    Ok(out)
}

#[derive(Debug, Clone)]
pub struct IrInfo {
    pub name: String,
    pub channels: usize,
    pub taps: usize,
    pub data: Vec<Vec<f32>>,
}

pub fn decode(blob: &[u8]) -> Result<IrInfo, String> {
    if blob.len() < HDR {
        return Err("IR payload too short".into());
    }
    let (magic, ch, flags, taps) = (u32le(blob, 0), blob[4] as usize, blob[5], u16le(blob, 6) as usize);
    if magic != MAGIC || !(1..=2).contains(&ch) || flags != 0 || !(1..=MAX_TAPS).contains(&taps) || blob.len() != HDR + 4 * ch * taps {
        return Err("bad IR payload header".into());
    }
    let raw = &blob[8..40];
    let end = raw.iter().position(|&c| c == 0).unwrap_or(32);
    if raw[end..].iter().any(|&c| c != 0) || raw[..end].iter().any(|&b| !(32..=126).contains(&b)) {
        return Err("bad IR name".into());
    }
    let mut data = vec![Vec::with_capacity(taps); ch];
    for c in 0..ch {
        for k in 0..taps {
            let o = HDR + 4 * (c * taps + k);
            let v = f32::from_le_bytes([blob[o], blob[o + 1], blob[o + 2], blob[o + 3]]);
            if !v.is_finite() || (v as f64).abs() > LIMIT {
                return Err("IR values must be finite and within +-8".into());
            }
            data[c].push(v);
        }
    }
    Ok(IrInfo { name: String::from_utf8_lossy(&raw[..end]).into_owned(), channels: ch, taps, data })
}

/// the payload with another name (same taps)
pub fn renamed(blob: &[u8], name: &str) -> Result<Vec<u8>, String> {
    let d = decode(blob)?;
    let chans: Vec<Vec<f64>> = d.data.iter().map(|c| c.iter().map(|&v| v as f64).collect()).collect();
    encode(name, &chans)
}

/// USB upload header: !U, slot 'a'/'b', LE length, LE CRC-32
pub fn frame_header(slot: usize, payload: &[u8]) -> Result<Vec<u8>, String> {
    if slot > 1 {
        return Err("IR slot must be A or B".into());
    }
    let mut h = vec![b'!', b'U', if slot == 0 { b'a' } else { b'b' }];
    h.extend_from_slice(&(payload.len() as u32).to_le_bytes());
    h.extend_from_slice(&crc32fast::hash(payload).to_le_bytes());
    Ok(h)
}

/// entries: (slot, payload) -> block bytes (at bank offset 0x8000)
pub fn build_block(entries: &[(usize, Vec<u8>)], bank_crc: u32) -> Result<Vec<u8>, String> {
    let mut sorted: Vec<&(usize, Vec<u8>)> = entries.iter().collect();
    sorted.sort_by_key(|e| e.0);
    let mut body = Vec::new();
    for (slot, p) in sorted {
        if *slot > 1 {
            return Err("IR slot must be A or B".into());
        }
        decode(p)?;
        let mut e = vec![*slot as u8, 0, 0, 0];
        e.extend_from_slice(&(p.len() as u32).to_le_bytes());
        e.extend_from_slice(p);
        let crc = crc32fast::hash(&e);
        body.extend_from_slice(&e);
        body.extend_from_slice(&crc.to_le_bytes());
    }
    if BLOCK_HDR + body.len() > BLOCK_MAX {
        return Err("IRs too large for the bank region".into());
    }
    let mut head = Vec::with_capacity(BLOCK_HDR);
    for w in [BLOCK_MAGIC, 1, entries.len() as u32, bank_crc, body.len() as u32, 0, 0] {
        head.extend_from_slice(&w.to_le_bytes());
    }
    let crc = crc32fast::hash(&head);
    head.extend_from_slice(&crc.to_le_bytes());
    head.extend_from_slice(&body);
    Ok(head)
}

/// Capture bank + IR block at 0x8000 (no IRs: the bank unchanged)
pub fn with_irs(bank: &[u8], entries: &[(usize, Vec<u8>)]) -> Result<Vec<u8>, String> {
    if entries.is_empty() {
        return Ok(bank.to_vec());
    }
    if bank.len() > BLOCK_OFFSET {
        return Err("capture bank too large for an IR block".into());
    }
    let crc = u32le(bank, 60);
    let mut out = bank.to_vec();
    out.resize(BLOCK_OFFSET, 0xFF);
    out.extend_from_slice(&build_block(entries, crc)?);
    Ok(out)
}

/// Magnitude response of an IR channel in dB at `freqs` (for the app's cab plot)
pub fn response_db(taps: &[f32], freqs: &[f64]) -> Vec<f64> {
    freqs
        .iter()
        .map(|&f| {
            let w = 2.0 * PI * f / 48000.0;
            let (mut re, mut im) = (0.0f64, 0.0f64);
            for (k, &h) in taps.iter().enumerate() {
                let a = w * k as f64;
                re += h as f64 * a.cos();
                im -= h as f64 * a.sin();
            }
            10.0 * (re * re + im * im).max(1e-20).log10()
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn roundtrip() {
        let mut taps = vec![0.0f64; 300];
        taps[3] = 1.0;
        taps[10] = -0.5;
        let p = encode("Cab", &[taps.clone()]).unwrap();
        let d = decode(&p).unwrap();
        assert_eq!((d.name.as_str(), d.channels, d.taps), ("Cab", 1, 300));
        assert_eq!(py_sum([1e16, 1.0, -1e16].into_iter()), 1.0);
    }
}
