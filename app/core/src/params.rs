//! Pedal parameter registry (twin of deskkit/pedal_settings.py and fw/dsp/pedal_params.h).
//! Values travel as int16: `!#IIVVVV` sets one live, `!sPRM` reports all (`PRM 01=3 10=-6 ...`).

/// id, name, min, max, default, unit scale (10 = stored in tenths)
pub struct Param {
    pub id: u8,
    pub name: &'static str,
    pub min: i16,
    pub max: i16,
    pub default: i16,
    pub tenths: bool,
}

const fn p(id: u8, name: &'static str, min: i16, max: i16, default: i16, tenths: bool) -> Param {
    Param { id, name, min, max, default, tenths }
}

pub static PARAMS: &[Param] = &[
    p(0x01, "mode", 1, 3, 3, false),
    p(0x02, "bypass", 0, 1, 0, false),
    p(0x03, "out_level", 0, 180, 0, true),
    p(0x10, "a_level", -240, 240, 0, true),
    p(0x11, "a_drive", -240, 240, 0, true),
    p(0x12, "a_bass", -120, 120, 0, true),
    p(0x13, "a_treble", -120, 120, 0, true),
    p(0x18, "b_level", -240, 240, 0, true),
    p(0x19, "b_drive", -240, 240, 0, true),
    p(0x1A, "b_bass", -120, 120, 0, true),
    p(0x1B, "b_treble", -120, 120, 0, true),
    p(0x20, "gate_on", 0, 1, 0, false),
    p(0x21, "gate_threshold", -90, -20, -60, false),
    p(0x22, "gate_range", -80, -6, -40, false),
    p(0x28, "comp_on", 0, 1, 0, false),
    p(0x29, "comp_threshold", -60, 0, -24, false),
    p(0x2A, "comp_ratio", 1, 20, 4, false),
    p(0x2B, "comp_makeup", 0, 24, 0, false),
    p(0x30, "rev_on", 0, 1, 0, false),
    p(0x31, "rev_mix", -40, 0, -12, false),
    p(0x32, "rev_decay", 2, 100, 18, true),
    p(0x33, "rev_tone", 1, 20, 6, false),
    p(0x34, "rev_predelay", 0, 39, 10, false),
    p(0x35, "rev_type", 0, 0, 0, false),
    p(0x36, "rev_mod", 0, 100, 30, false),
    p(0x37, "rev_mod_rate", 1, 30, 10, true),
    p(0x38, "rev_low", 5, 20, 10, true),
    p(0x40, "eq_on", 0, 1, 0, false),
    p(0x41, "eq_position", 0, 1, 1, false),
    p(0x42, "eq_lowcut_on", 0, 1, 0, false),
    p(0x43, "eq_lowcut_hz", 20, 300, 80, false),
    p(0x44, "eq_highcut_on", 0, 1, 0, false),
    p(0x45, "eq_highcut", 20, 200, 80, true),
    p(0x48, "eq_31", -120, 120, 0, true),
    p(0x49, "eq_62", -120, 120, 0, true),
    p(0x4A, "eq_125", -120, 120, 0, true),
    p(0x4B, "eq_250", -120, 120, 0, true),
    p(0x4C, "eq_500", -120, 120, 0, true),
    p(0x4D, "eq_1k", -120, 120, 0, true),
    p(0x4E, "eq_2k", -120, 120, 0, true),
    p(0x4F, "eq_4k", -120, 120, 0, true),
    p(0x50, "eq_8k", -120, 120, 0, true),
    p(0x51, "eq_16k", -120, 120, 0, true),
    p(0x58, "ir_on", 0, 1, 0, false),
    p(0x59, "ir_mix", 0, 100, 100, false),
    p(0x5A, "ir_a_level", -240, 120, 0, true),
    p(0x5B, "ir_b_level", -240, 120, 0, true),
];

pub fn by_id(id: u8) -> Option<&'static Param> {
    PARAMS.iter().find(|p| p.id == id)
}

pub fn by_name(name: &str) -> Option<&'static Param> {
    PARAMS.iter().find(|p| p.name == name)
}

pub fn valid(id: u8, v: i32) -> bool {
    by_id(id).map_or(false, |p| (p.min as i32..=p.max as i32).contains(&v))
}

/// UI value (dB, s, Hz, ...) -> register value. Tenths must be exact 0.1 steps, the rest whole.
pub fn to_value(name: &str, x: f64) -> Result<(u8, i16), String> {
    let p = by_name(name).ok_or_else(|| format!("unknown parameter {name}"))?;
    let v = if p.tenths {
        let v = (x * 10.0).round_ties_even();
        if (v / 10.0 - x).abs() > 1e-6 {
            return Err(format!("{name}: 0.1 steps only ({x})"));
        }
        v
    } else {
        let v = x.trunc();
        if v != x {
            return Err(format!("{name}: whole numbers only ({x})"));
        }
        v
    };
    if !v.is_finite() || !valid(p.id, v as i32) {
        return Err(format!("{name} out of range: {x}"));
    }
    Ok((p.id, v as i16))
}

pub fn mode_value(mode: &str) -> Option<i16> {
    match mode {
        "a" => Some(1),
        "b" => Some(2),
        "stereo" => Some(3),
        _ => None,
    }
}

pub fn from_value(id: u8, v: i16) -> f64 {
    match by_id(id) {
        Some(p) if p.tenths => v as f64 / 10.0,
        _ => v as f64,
    }
}

/// Console token for a live change: `#IIVVVV` (value as two's-complement int16).
pub fn set_token(id: u8, v: i16) -> Result<String, String> {
    if !valid(id, v as i32) {
        return Err(format!("parameter {id:#04x} value {v} out of range"));
    }
    Ok(format!("#{:02x}{:04x}", id, v as u16))
}

/// `PRM 01=3 10=-6 ...` (hex id = decimal value) -> pairs in line order.
pub fn parse_prm(line: &str) -> Result<Vec<(u8, i16)>, String> {
    if !line.starts_with("PRM") {
        return Err("not a PRM line".into());
    }
    let mut out: Vec<(u8, i16)> = Vec::new();
    for item in line.split_whitespace().skip(1) {
        if let Some((k, v)) = item.split_once('=') {
            let id = u8::from_str_radix(k, 16).map_err(|_| format!("bad PRM id {k}"))?;
            let v: i16 = v.parse().map_err(|_| format!("bad PRM value {v}"))?;
            if let Some(e) = out.iter_mut().find(|e| e.0 == id) {
                e.1 = v;
            } else {
                out.push((id, v));
            }
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn tokens() {
        assert_eq!(set_token(0x10, -6).unwrap(), "#10fffa");
        assert_eq!(to_value("a_level", -0.6).unwrap(), (0x10, -6));
        assert!(to_value("a_level", -0.65).is_err());
        assert!(to_value("gate_threshold", -95.0).is_err());
        assert_eq!(to_value("eq_highcut", 6.5).unwrap(), (0x45, 65));
        assert_eq!(parse_prm("PRM 01=3 10=-6 45=80").unwrap(), vec![(1, 3), (0x10, -6), (0x45, 80)]);
        assert_eq!(from_value(0x45, 80), 8.0);
    }
}
