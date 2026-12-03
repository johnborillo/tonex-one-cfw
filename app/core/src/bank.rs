//! The 64 KB capture bank region Save amps writes (twin of deskkit/capture_bank.py,
//! deskkit/pedal_settings.py with_bank/encode and nam_app.Pedal.bank_image):
//!   +0x0000 capture bank (A/B captures, mode, per-amp drive/level in half-dB)
//!   +0x8000 cab IR block (ir.rs), +0xE000 the first settings record (the editor's values).
use crate::capture::{decode_metadata, weight_bytes, META_SIZE};
use crate::params;

pub const MAGIC: u32 = 0x3142_434E;
pub const VERSION: u32 = 1;
pub const HDR: usize = 64;
pub const SETTINGS_OFFSET: usize = 0xE000;

pub fn entry_size() -> usize {
    4 + META_SIZE + weight_bytes() + 8
}

/// Python `round(float(db) * 2)` (ties to even) with its range check
fn half(db: f64, lo: i32, hi: i32, what: &str) -> Result<i32, String> {
    let h = (db * 2.0).round_ties_even();
    if (h / 2.0 - db).abs() > 1e-9 || !(lo as f64..=hi as f64).contains(&h) {
        return Err(format!("{what} out of range or not in 0.5 dB steps: {db}"));
    }
    Ok(h as i32)
}

/// Library value -> the half-dB the bank stores (`round(db * 2) / 2`, ties to even)
pub fn to_half_db(db: f64) -> f64 {
    (db * 2.0).round_ties_even() / 2.0
}

pub struct Entry {
    pub slot: usize,
    pub weights: Vec<u8>,
    pub metadata: Vec<u8>,
    pub input_db: f64,
    pub output_db: f64,
}

/// mode: None, "a", "b" or "stereo"
pub fn build(entries: &[Entry], mode: Option<&str>, output_db: f64, trim_db: f64) -> Result<Vec<u8>, String> {
    let mode_v: u32 = match mode {
        None => 0,
        Some("a") => 1,
        Some("b") => 2,
        Some("stereo") => 3,
        Some(_) => return Err("mode must be None, a, b or stereo".into()),
    };
    let slots: Vec<usize> = entries.iter().map(|e| e.slot).collect();
    if entries.len() > 2 || slots.iter().any(|&s| s > 1) || (slots.len() == 2 && slots[0] == slots[1]) {
        return Err("at most one capture per slot A/B".into());
    }
    let need: &[usize] = match mode_v {
        1 => &[0],
        2 => &[1],
        3 => &[0, 1],
        _ => &[],
    };
    if need.iter().any(|s| !slots.contains(s)) {
        return Err(format!("mode {} needs captures in {}", mode.unwrap_or(""), need.iter().map(|&s| if s == 0 { "A" } else { "B" }).collect::<Vec<_>>().join(" and ")));
    }
    let mut head = Vec::with_capacity(HDR);
    for w in [MAGIC, VERSION, HDR as u32, entry_size() as u32, entries.len() as u32, mode_v,
              half(output_db, -80, 12, "output")? as u32, half(trim_db, -48, 48, "input trim")? as u32] {
        head.extend_from_slice(&w.to_le_bytes());
    }
    head.resize(60, 0);
    let crc = crc32fast::hash(&head);
    head.extend_from_slice(&crc.to_le_bytes());
    let mut out = head;
    let mut sorted: Vec<&Entry> = entries.iter().collect();
    sorted.sort_by_key(|e| e.slot);
    for e in sorted {
        if e.weights.len() != weight_bytes() || e.metadata.len() != META_SIZE {
            return Err("weights/metadata have the wrong size".into());
        }
        decode_metadata(&e.metadata)?;
        let mut body = vec![e.slot as u8, 0, half(e.input_db, -48, 48, "amp input")? as i8 as u8, half(e.output_db, -48, 48, "amp output")? as i8 as u8];
        body.extend_from_slice(&e.metadata);
        body.extend_from_slice(&e.weights);
        body.extend_from_slice(&crc32fast::hash(&e.weights).to_le_bytes());
        let crc = crc32fast::hash(&body);
        out.extend_from_slice(&body);
        out.extend_from_slice(&crc.to_le_bytes());
    }
    Ok(out)
}

/// saved settings record v4 (fw/dsp/pedal_settings.h): 256 bytes
pub fn settings_record(params: &[(u8, i16)], bank_crc: u32, seq: u32) -> Result<Vec<u8>, String> {
    const SET_MAGIC: u32 = 0x3253_504E;
    if seq == 0 || seq == u32::MAX || params.len() > 78 {
        return Err("bad settings".into());
    }
    let mut body = Vec::with_capacity(256);
    body.extend_from_slice(&SET_MAGIC.to_le_bytes());
    body.extend_from_slice(&seq.to_le_bytes());
    body.extend_from_slice(&bank_crc.to_le_bytes());
    body.push(4);
    body.push(params.len() as u8);
    body.extend_from_slice(&0u16.to_le_bytes());
    for &(id, v) in params {
        if id == 0 {
            return Err(format!("bad pair {id}={v}"));
        }
        if params::by_id(id).is_some() && !params::valid(id, v as i32) {
            return Err(format!("{} out of range: {v}", params::by_id(id).unwrap().name));
        }
        body.push(id);
        body.extend_from_slice(&v.to_le_bytes());
    }
    body.resize(252, 0);
    let crc = crc32fast::hash(&body);
    body.extend_from_slice(&crc.to_le_bytes());
    Ok(body)
}

/// The 64 KB region image: bank + a first settings record (seq 1) at 0xE000
pub fn with_settings(bank: &[u8], params: &[(u8, i16)]) -> Result<Vec<u8>, String> {
    if bank.len() > SETTINGS_OFFSET {
        return Err("bank too large to leave room for pedal settings".into());
    }
    let crc = u32::from_le_bytes([bank[60], bank[61], bank[62], bank[63]]);
    let mut out = bank.to_vec();
    out.resize(SETTINGS_OFFSET, 0xFF);
    out.extend_from_slice(&settings_record(params, crc, 1)?);
    Ok(out)
}

/// summary of a bank (header + entries), for the app's save confirmation
pub fn entries_summary(bank: &[u8]) -> Result<Vec<(usize, String)>, String> {
    if bank.len() < HDR {
        return Err("bank too short".into());
    }
    let count = u32::from_le_bytes([bank[16], bank[17], bank[18], bank[19]]) as usize;
    let mut out = Vec::new();
    for k in 0..count {
        let p = HDR + k * entry_size();
        let m = decode_metadata(&bank[p + 4..p + 4 + META_SIZE])?;
        out.push((bank[p] as usize, m.name.unwrap_or_default()));
    }
    Ok(out)
}

/// The image "Save amps to pedal" writes (nam_app.Pedal.bank_image): the library's A/B
/// captures and last mode, its cab IRs at +0x8000, and `params` (the pedal's registry as last
/// reported, in PRM order) as the first settings record. Output level and trim stay native.
pub fn from_library(lib: &crate::library::Library, params: &[(u8, i16)]) -> Result<Vec<u8>, String> {
    let mut entries = Vec::new();
    for (slot, id) in lib.assigned() {
        let info = lib.get(&id)?;
        let name = info.get("name").and_then(serde_json::Value::as_str).unwrap_or("capture").to_string();
        let c = crate::capture::convert_model(&lib.raw(&id)?, &name, Some(&name), None)?;
        entries.push(Entry {
            slot,
            weights: c.weights,
            metadata: c.metadata,
            input_db: to_half_db(crate::library::Library::amp_value(&info, "input_db")),
            output_db: to_half_db(crate::library::Library::amp_value(&info, "output_db")),
        });
    }
    let have: Vec<usize> = entries.iter().map(|e| e.slot).collect();
    let mut mode = lib.mode();
    let ok = match mode.as_deref() {
        Some("stereo") => have.contains(&0) && have.contains(&1),
        Some("a") => have.contains(&0),
        Some("b") => have.contains(&1),
        _ => true,
    };
    if !ok {
        mode = None;
    }
    let bank = build(&entries, mode.as_deref(), 0.0, 0.0)?;
    let irs: Vec<(usize, Vec<u8>)> = lib.assigned_irs().into_iter().map(|(s, id)| Ok((s, lib.ir_payload(&id)?))).collect::<Result<_, String>>()?;
    let bank = crate::ir::with_irs(&bank, &irs)?;
    let regs: Vec<(u8, i16)> = params.iter().copied().filter(|(id, v)| crate::params::by_id(*id).is_some() && crate::params::valid(*id, *v as i32)).collect();
    if regs.is_empty() {
        return Ok(bank);
    }
    with_settings(&bank, &regs)
}
