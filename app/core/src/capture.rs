//! A2-Lite captures: .nam validation, kernel weight order and the USB upload frames
//! (twin of deskkit/a2_model.py and deskkit/capture_protocol.py; byte-for-byte, see
//! tools/tests/test_app_conformance.py).
use serde_json::Value;
use sha2::{Digest, Sha256};

pub const SLOTS: usize = 2;
const KERNELS: [usize; 23] = [6, 6, 6, 6, 6, 6, 6, 6, 6, 6, 6, 6, 6, 6, 15, 15, 6, 6, 6, 6, 6, 6, 6];
const DILATIONS: [usize; 23] = [1, 3, 7, 17, 41, 101, 239, 1, 3, 7, 17, 41, 101, 239, 1, 13, 1, 3, 7, 17, 41, 101, 239];
const HEAD_K: usize = 16;
pub const META_SIZE: usize = 4 + 32 + 32 + 4;

pub fn weight_count(c: usize) -> usize {
    c + KERNELS.iter().map(|k| k * c * c + c + c + c * c + c).sum::<usize>() + HEAD_K * c + 2
}

pub fn weight_bytes() -> usize {
    weight_count(3) * 4
}

/// Python truthiness for JSON values
fn truthy(v: Option<&Value>) -> bool {
    match v {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(Value::Number(n)) => n.as_f64().map_or(true, |x| x != 0.0),
        Some(Value::String(s)) => !s.is_empty(),
        Some(Value::Array(a)) => !a.is_empty(),
        Some(Value::Object(o)) => !o.is_empty(),
    }
}

fn num(v: Option<&Value>) -> Option<f64> {
    match v {
        Some(Value::Number(n)) => n.as_f64(),
        Some(Value::Bool(b)) => Some(if *b { 1.0 } else { 0.0 }),
        _ => None,
    }
}

/// `get(key, default)` == number
fn num_is(o: &serde_json::Map<String, Value>, key: &str, default: f64, want: f64) -> bool {
    match o.get(key) {
        None => default == want,
        v => num(v) == Some(want),
    }
}

fn list_eq(v: Option<&Value>, want: &[usize]) -> bool {
    match v {
        Some(Value::Array(a)) => a.len() == want.len() && a.iter().zip(want).all(|(x, w)| num(Some(x)) == Some(*w as f64)),
        _ => false,
    }
}

fn obj<'a>(v: &'a Value, what: &str) -> Result<&'a serde_json::Map<String, Value>, String> {
    v.as_object().ok_or_else(|| format!("invalid A2 capture: {what} is not an object"))
}

/// Channel count if `model` (a WaveNet .nam object) has the exact A2 shape.
pub fn check_a2(model: &Value) -> Result<usize, String> {
    let m = obj(model, "model")?;
    if m.get("architecture").and_then(Value::as_str) != Some("WaveNet") {
        return Err("not a WaveNet".into());
    }
    let cfg = obj(m.get("config").ok_or("invalid A2 capture: 'config'")?, "config")?;
    let layers = match cfg.get("layers") {
        None => Vec::new(),
        Some(Value::Array(a)) => a.clone(),
        Some(_) => return Err("invalid A2 capture: layers".into()),
    };
    let not_none = |k: &str| cfg.get(k).map_or(false, |v| !v.is_null());
    if layers.len() != 1 || not_none("head") || not_none("condition_dsp") {
        return Err("A2 requires one layer array, no post-stack head, no condition DSP".into());
    }
    if !num_is(cfg, "in_channels", 1.0, 1.0) || !matches!(cfg.get("head_scale"), Some(Value::Number(_)) | Some(Value::Bool(_))) {
        return Err("A2 requires mono input and a numeric head_scale".into());
    }
    let la = obj(&layers[0], "layer")?;
    let c = match num(la.get("channels")) {
        Some(x) if x == 3.0 || x == 8.0 => x as usize,
        _ => return Err("A2 requires channels == bottleneck in {3, 8}".into()),
    };
    if num(la.get("bottleneck")) != Some(c as f64) {
        return Err("A2 requires channels == bottleneck in {3, 8}".into());
    }
    if num(la.get("input_size")) != Some(1.0) || num(la.get("condition_size")) != Some(1.0) {
        return Err("A2 requires input/condition size 1".into());
    }
    if !list_eq(la.get("kernel_sizes"), &KERNELS) || !list_eq(la.get("dilations"), &DILATIONS) {
        return Err("kernel sizes / dilations differ from A2".into());
    }
    let acts_ok = match la.get("activation") {
        Some(Value::Array(a)) => {
            a.len() == 23
                && a.iter().all(|x| match x.as_object() {
                    Some(o) => {
                        o.get("type").and_then(Value::as_str) == Some("LeakyReLU")
                            && num(Some(o.get("negative_slope").unwrap_or(&Value::from(0))))
                                .map_or(false, |s| (s - 0.01).abs() <= 1e-7)
                    }
                    None => false,
                })
        }
        _ => false,
    };
    if !acts_ok {
        return Err("A2 requires LeakyReLU(0.01) on every layer".into());
    }
    match la.get("gating_mode") {
        None | Some(Value::Null) => {}
        Some(Value::Array(g)) if g.len() == 23 && g.iter().all(|x| x.as_str() == Some("none")) => {}
        Some(_) => return Err("gated layers are not A2".into()),
    }
    if la.get("gated") == Some(&Value::Bool(true)) {
        return Err("gated layers are not A2".into());
    }
    match la.get("secondary_activation") {
        None | Some(Value::Null) => {}
        Some(Value::Array(s)) if s.len() == 23 && s.iter().all(Value::is_null) => {}
        Some(_) => return Err("secondary activations are not A2".into()),
    }
    if let Some(Value::Object(h)) = la.get("head1x1") {
        if truthy(h.get("active")) {
            return Err("head1x1 is not A2".into());
        }
    }
    match la.get("layer1x1") {
        Some(Value::Object(l1)) if truthy(l1.get("active")) && num_is(l1, "groups", 1.0, 1.0) => {}
        _ => return Err("A2 requires an active, ungrouped layer1x1".into()),
    }
    match la.get("head") {
        Some(Value::Object(h))
            if num(h.get("out_channels")) == Some(1.0)
                && num(h.get("kernel_size")) == Some(HEAD_K as f64)
                && num_is(h, "head_dilation", 1.0, 1.0)
                && truthy(h.get("bias")) => {}
        _ => return Err("A2 head must be out=1, kernel 16, bias".into()),
    }
    for key in [
        "conv_pre_film", "conv_post_film", "input_mixin_pre_film", "input_mixin_post_film",
        "activation_pre_film", "activation_post_film", "layer1x1_post_film", "head1x1_post_film",
    ] {
        match la.get(key) {
            None | Some(Value::Null) | Some(Value::Bool(false)) => {}
            Some(Value::Object(f)) if !truthy(f.get("active")) => {}
            Some(Value::Number(n)) if n.as_f64() == Some(0.0) => {}
            Some(_) => return Err("FiLM is not A2".into()),
        }
    }
    if !num_is(la, "groups_input", 1.0, 1.0) || !num_is(la, "groups_input_mixin", 1.0, 1.0) || la.get("slimmable").map_or(false, |v| !v.is_null()) {
        return Err("grouped/slimmable layers are not A2".into());
    }
    let w = m.get("weights").and_then(Value::as_array).ok_or("invalid A2 capture: 'weights'")?;
    let finite = w.iter().all(|x| num(Some(x)).map_or(false, f64::is_finite));
    if w.len() != weight_count(c) || !finite {
        return Err(format!("expected {} finite weights, got {}", weight_count(c), w.len()));
    }
    match num(m.get("sample_rate")) {
        Some(r) if (8000.0..=192000.0).contains(&r) => {}
        _ => return Err("known sample rate required".into()),
    }
    Ok(c)
}

/// Upstream stream order -> kernel layout (fw/dsp/nam_a2.h).
pub fn permute(w: &[f64], c: usize) -> Result<Vec<f64>, String> {
    let mut it = w.iter().copied();
    let mut next = || it.next().ok_or_else(|| "invalid A2 capture: too few weights".to_string());
    let mut out = Vec::with_capacity(w.len());
    for _ in 0..c {
        out.push(next()?);
    }
    for &k_size in KERNELS.iter() {
        let mut conv = vec![0.0f64; k_size * c * c]; // [k][i][j]
        for i in 0..c {
            for j in 0..c {
                for k in 0..k_size {
                    conv[(k * c + i) * c + j] = next()?;
                }
            }
        }
        out.extend_from_slice(&conv);
        for _ in 0..(c + c + c * c + c) {
            out.push(next()?); // conv bias, input mixin, layer1x1 [i][j], layer1x1 bias
        }
    }
    let mut head = vec![0.0f64; HEAD_K * c];
    for j in 0..c {
        for k in 0..HEAD_K {
            head[k * c + j] = next()?;
        }
    }
    out.extend_from_slice(&head);
    out.push(next()?);
    out.push(next()?);
    if next().is_ok() {
        return Err("trailing weights".into());
    }
    Ok(out)
}

/// The `channels`-channel WaveNet of a SlimmableContainer, or the model itself.
pub fn select(model: &Value, channels: usize) -> Result<(Value, String), String> {
    if model.get("architecture").and_then(Value::as_str) == Some("SlimmableContainer") {
        let subs = model
            .get("config")
            .and_then(|c| c.get("submodels"))
            .and_then(Value::as_array)
            .ok_or("invalid A2 capture: 'submodels'")?;
        for (index, sub) in subs.iter().enumerate() {
            let m = sub.get("model").ok_or("invalid A2 capture: 'model'")?;
            if m.get("architecture").and_then(Value::as_str) == Some("WaveNet") {
                let ch = m
                    .get("config")
                    .and_then(|c| c.get("layers"))
                    .and_then(|l| l.get(0))
                    .ok_or("invalid A2 capture: 'layers'")?
                    .get("channels");
                if num(ch) == Some(channels as f64) {
                    let mut m = m.clone();
                    if let Some(o) = m.as_object_mut() {
                        if !o.contains_key("sample_rate") {
                            o.insert("sample_rate".into(), model.get("sample_rate").cloned().unwrap_or(Value::Null));
                        }
                    }
                    let mv = match sub.get("max_value") {
                        None | Some(Value::Null) => "None".to_string(),
                        Some(v) => v.to_string(),
                    };
                    return Ok((m, format!("submodels[{index}] (max_value={mv})")));
                }
            }
        }
        return Err(format!("no {channels}-channel WaveNet submodel in container"));
    }
    Ok((model.clone(), "top-level WaveNet".into()))
}

#[derive(Debug, Clone, PartialEq)]
pub struct Metadata {
    pub name: Option<String>,
    pub sha256: Option<String>,
    pub loudness: Option<f64>,
    pub balance_db: Option<u8>,
}

pub fn encode_metadata(m: &Metadata) -> Result<Vec<u8>, String> {
    let mut flags = 0u8;
    let mut name = [0u8; 32];
    let mut sha = [0u8; 32];
    if let Some(n) = &m.name {
        let b = n.as_bytes();
        if !n.is_ascii() || b.len() > 32 || b.iter().any(|&c| !(32..=126).contains(&c)) {
            return Err("name must be at most 32 printable ASCII characters".into());
        }
        name[..b.len()].copy_from_slice(b);
        flags |= 1;
    }
    if let Some(s) = &m.sha256 {
        if s.len() != 64 || !s.bytes().all(|c| c.is_ascii_hexdigit()) {
            return Err("source SHA256 must contain 64 hex digits".into());
        }
        for i in 0..32 {
            sha[i] = u8::from_str_radix(&s[2 * i..2 * i + 2], 16).unwrap();
        }
        flags |= 2;
    }
    if let Some(l) = m.loudness {
        if !l.is_finite() || !(-200.0..=100.0).contains(&l) {
            return Err("loudness must be finite and between -200 and +100".into());
        }
        flags |= 4;
    }
    if let Some(b) = m.balance_db {
        if b > 15 {
            return Err("balance must be 0..15 dB attenuation".into());
        }
        flags |= 8;
    }
    let mut out = vec![1u8, flags, m.balance_db.unwrap_or(0), 0];
    out.extend_from_slice(&name);
    out.extend_from_slice(&sha);
    out.extend_from_slice(&(m.loudness.unwrap_or(0.0) as f32).to_le_bytes());
    Ok(out)
}

pub fn decode_metadata(p: &[u8]) -> Result<Metadata, String> {
    if p.len() != META_SIZE {
        return Err("wrong metadata length".into());
    }
    let (version, flags, balance, reserved) = (p[0], p[1], p[2], p[3]);
    if version != 1 || flags & !15 != 0 || reserved != 0 {
        return Err("unknown metadata format".into());
    }
    let raw = &p[4..36];
    let end = raw.iter().position(|&c| c == 0).unwrap_or(32);
    if raw[end..].iter().any(|&c| c != 0) {
        return Err("invalid name padding".into());
    }
    let name = String::from_utf8(raw[..end].to_vec()).map_err(|_| "bad name")?;
    let sha: String = p[36..68].iter().map(|b| format!("{b:02x}")).collect();
    let loud = f32::from_le_bytes([p[68], p[69], p[70], p[71]]) as f64;
    let m = Metadata {
        name: (flags & 1 != 0).then_some(name),
        sha256: (flags & 2 != 0).then_some(sha),
        loudness: (flags & 4 != 0).then_some(loud),
        balance_db: (flags & 8 != 0).then_some(balance),
    };
    encode_metadata(&m)?;
    Ok(m)
}

pub fn frame_header(slot: usize, payload: &[u8], kind: char) -> Result<Vec<u8>, String> {
    if slot >= SLOTS {
        return Err("slot must be 0 or 1".into());
    }
    let want = match kind {
        'U' => weight_bytes(),
        'u' => META_SIZE,
        _ => return Err("unknown frame kind".into()),
    };
    if payload.len() != want {
        return Err("wrong payload length".into());
    }
    let mut h = vec![b'!', kind as u8, b'0' + slot as u8];
    h.extend_from_slice(&(payload.len() as u32).to_le_bytes());
    h.extend_from_slice(&crc32fast::hash(payload).to_le_bytes());
    Ok(h)
}

pub struct Converted {
    pub weights: Vec<u8>,
    pub metadata: Vec<u8>,
    pub name: String,
    pub source_sha256: String,
    pub submodel: String,
    pub weight_count: usize,
}

pub fn sha256_hex(raw: &[u8]) -> String {
    Sha256::digest(raw).iter().map(|b| format!("{b:02x}")).collect()
}

/// Python's `str.encode('ascii', errors='replace').decode()[:32]`
pub fn ascii_replace(s: &str, max: usize) -> String {
    s.chars().map(|c| if c.is_ascii() { c } else { '?' }).take(max).collect()
}

/// .nam bytes -> upload payloads (convert_model in capture_protocol.py).
pub fn convert_model(raw: &[u8], fallback_name: &str, name: Option<&str>, balance_db: Option<u8>) -> Result<Converted, String> {
    let top: Value = serde_json::from_slice(raw).map_err(|e| format!("invalid A2 capture: {e}"))?;
    if !top.is_object() {
        return Err("capture JSON must be an object".into());
    }
    let (model, selected) = match select(&top, 3) {
        Ok(x) => x,
        Err(e) => {
            if top.get("architecture").and_then(Value::as_str) == Some("SlimmableContainer") {
                if let Ok((full, _)) = select(&top, 8) {
                    if check_a2(&full) == Ok(8) {
                        return Err("A2-Full (8 channels) is not supported in real time; use A2-Lite".into());
                    }
                }
            }
            return Err(e);
        }
    };
    let channels = check_a2(&model)?;
    if channels == 8 {
        return Err("A2-Full (8 channels) is not supported in real time; use A2-Lite".into());
    }
    if num(model.get("sample_rate")) != Some(48000.0) {
        return Err("runtime captures require a 48 kHz sample rate".into());
    }
    let w: Vec<f64> = model["weights"].as_array().unwrap().iter().map(|x| num(Some(x)).unwrap()).collect();
    let weights = permute(&w, channels)?;
    let mut blob = Vec::with_capacity(weights.len() * 4);
    for v in &weights {
        let f = *v as f32;
        if !f.is_finite() {
            return Err("weights must remain finite in float32".into());
        }
        blob.extend_from_slice(&f.to_le_bytes());
    }
    let mut meta = serde_json::Map::new();
    for src in [top.get("metadata"), model.get("metadata")] {
        if let Some(Value::Object(o)) = src {
            for (k, v) in o {
                meta.insert(k.clone(), v.clone());
            }
        }
    }
    let name = match name {
        Some(n) => n.to_string(),
        None => {
            let n = match meta.get("name") {
                Some(v) if truthy(Some(v)) => match v {
                    Value::String(s) => s.clone(),
                    other => other.to_string(),
                },
                _ => fallback_name.to_string(),
            };
            ascii_replace(&n, 32)
        }
    };
    let source_sha = sha256_hex(raw);
    let loudness = match meta.get("loudness") {
        None | Some(Value::Null) => None,
        Some(Value::Number(n)) => n.as_f64(),
        Some(_) => return Err("invalid A2 capture: loudness".into()),
    };
    let metadata = encode_metadata(&Metadata { name: Some(name.clone()), sha256: Some(source_sha.clone()), loudness, balance_db })?;
    Ok(Converted { weights: blob, metadata, name, source_sha256: source_sha, submodel: selected, weight_count: weights.len() })
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn counts() {
        assert_eq!(weight_bytes(), weight_count(3) * 4);
        let m = Metadata { name: Some("Amp".into()), sha256: None, loudness: Some(-12.5), balance_db: None };
        let e = encode_metadata(&m).unwrap();
        assert_eq!(e.len(), META_SIZE);
        assert_eq!(decode_metadata(&e).unwrap(), m);
        assert_eq!(ascii_replace("Mésa Boogie", 32), "M?sa Boogie");
    }
}
