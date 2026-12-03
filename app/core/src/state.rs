//! The app's view of the pedal, updated from its status lines (twin of nam_app.apply_line).
use crate::params;
use serde_json::{json, Map, Value};

pub const FULL_SCALE: f64 = 8388608.0;

pub fn dbfs(peak: f64) -> f64 {
    if peak <= 0.0 {
        -120.0
    } else {
        (20.0 * (peak / FULL_SCALE).log10()).max(-120.0)
    }
}

pub fn new_state() -> Value {
    json!({
        "device": "searching", "message": "", "busy": null, "error": null,
        "meters": {}, "dsp": {}, "audio": {}, "slots": {}, "irs": {},
        "ui": {"mode": null, "bypass": false, "muted": true, "output_db": 0.0, "trim_db": 0.0},
        "calibration": {}, "params": {}, "pedal_save": {}, "captures_changed": false, "master": {},
        "boot": {}, "firmware_spectrum": false
    })
}

/// `key=value` fields of a status line
pub fn fields(line: &str) -> Map<String, Value> {
    let mut m = Map::new();
    for tok in line.split_whitespace() {
        if let Some((k, v)) = tok.split_once('=') {
            if !k.is_empty() && k.chars().all(|c| c.is_ascii_alphanumeric() || c == '_') && !v.is_empty() {
                m.insert(k.to_string(), json!(v));
            }
        }
    }
    m
}

fn f_str<'a>(f: &'a Map<String, Value>, k: &str) -> Option<&'a str> {
    f.get(k).and_then(Value::as_str)
}

fn f_int(f: &Map<String, Value>, k: &str) -> Option<i64> {
    f_str(f, k).and_then(|s| s.parse::<i64>().ok())
}

/// leading integer of a field (Python re.match(r'-?\d+'))
fn lead_int(s: Option<&str>) -> Option<i64> {
    let s = s?;
    let end = s.char_indices().take_while(|&(i, c)| c.is_ascii_digit() || (i == 0 && c == '-')).last().map(|(i, c)| i + c.len_utf8())?;
    s[..end].parse().ok()
}

/// Registry values of the last PRM line, in its order (for Save amps' settings record)
pub fn prm_pairs(state: &Value) -> Vec<(u8, i16)> {
    state["params_raw"]
        .as_array()
        .map(|a| a.iter().filter_map(|p| Some((p.get(0)?.as_u64()? as u8, p.get(1)?.as_i64()? as i16))).collect())
        .unwrap_or_default()
}

/// Update the state from one pedal line. Returns "meters" for MTR lines, "state" when
/// something else the UI shows changed, "" otherwise.
pub fn apply_line(state: &mut Value, line: &str) -> &'static str {
    if let Some(rest) = line.strip_prefix("MTR ") {
        let f = fields(rest);
        let m = state["meters"].as_object_mut().unwrap();
        for key in ["in", "l", "r"] {
            let v = dbfs(f_str(&f, key).and_then(|s| i64::from_str_radix(s, 16).ok()).unwrap_or(0) as f64);
            m.insert(key.into(), json!(v));
        }
        m.insert("clips".into(), json!(f_int(&f, "clips").unwrap_or(0)));
        if let Some(gr) = f_int(&f, "gr") {
            m.insert("gr".into(), json!(gr as f64 / 10.0));
        }
        if let Some(g) = f_int(&f, "gate") {
            m.insert("gate".into(), json!(g));
        }
        if let Some(c) = f_str(&f, "chg").and_then(|s| s.parse::<u64>().ok()) {
            if c <= 0xFFFF_FFFF {
                m.insert("chg".into(), json!(c));
            }
        }
        let inp = m["in"].as_f64().unwrap_or(-120.0);
        let cal = state["calibration"].as_object_mut().unwrap();
        let peak = cal.get("peak").and_then(Value::as_f64).unwrap_or(-120.0);
        cal.insert("peak".into(), json!(peak.max(inp)));
        return "meters";
    }
    if line.starts_with("DSP ") {
        let f = fields(line);
        let d = state["dsp"].as_object_mut().unwrap();
        for key in ["rate", "late", "proc_max", "deadline_cycles", "guard", "dac"] {
            if let Some(v) = f_int(&f, key) {
                d.insert(key.into(), json!(v));
            }
        }
        for key in ["mode", "proc", "nam_model"] {
            if let Some(v) = f_str(&f, key) {
                d.insert(key.into(), json!(v));
            }
        }
        let (pm, dl) = (d.get("proc_max").and_then(Value::as_f64), d.get("deadline_cycles").and_then(Value::as_f64));
        if let (Some(pm), Some(dl)) = (pm, dl) {
            if dl > 0.0 {
                d.insert("cpu".into(), json!((1000.0 * pm / dl).round() / 10.0));
            }
        }
        return "state";
    }
    if line.starts_with("A2 ") {
        let f = fields(line);
        let d = state["dsp"].as_object_mut().unwrap();
        d.insert("stereo".into(), json!(f_str(&f, "a2_stereo") == Some("1")));
        d.insert("bal".into(), f.get("bal").cloned().unwrap_or(Value::Null));
        d.insert("trim".into(), f.get("a2_trim").cloned().unwrap_or(Value::Null));
        for key in ["amp_in", "amp_out"] {
            let fine: Vec<Option<i64>> = f_str(&f, &format!("{key}_t")).map(|s| s.split('/').map(|p| p.parse().ok()).collect()).unwrap_or_default();
            let half: Vec<Option<i64>> = f_str(&f, key).map(|s| s.split('/').map(|p| p.parse().ok()).collect()).unwrap_or_default();
            if fine.len() == 2 && fine.iter().all(Option::is_some) {
                d.insert(key.into(), json!([fine[0].unwrap() as f64 / 10.0, fine[1].unwrap() as f64 / 10.0]));
            } else if half.len() == 2 && half.iter().all(Option::is_some) {
                d.insert(key.into(), json!([half[0].unwrap() as f64 / 2.0, half[1].unwrap() as f64 / 2.0]));
            }
        }
        return "state";
    }
    if let Some(js) = line.strip_prefix("IRSLOT ") {
        if js.starts_with('{') {
            if let Ok(v) = serde_json::from_str::<Value>(js) {
                if let Some(s) = v.get("slot").and_then(Value::as_str) {
                    let k = if s == "a" { "0" } else if s == "b" { "1" } else { return "" };
                    state["irs"][k] = v;
                    state["firmware_irs"] = json!(true);
                    return "state";
                }
            }
        }
        return "";
    }
    if let Some(js) = line.strip_prefix("A2SLOT ") {
        if let Ok(v) = serde_json::from_str::<Value>(js) {
            if let Some(s) = v.get("slot").and_then(Value::as_i64) {
                state["slots"][s.to_string()] = v;
                return "state";
            }
        }
        return "";
    }
    if line.starts_with("[a ") {
        let on = line.contains("out=ON");
        state["audio"]["out"] = json!(if on { "ON" } else { "muted" });
        state["ui"]["muted"] = json!(!on);
        if let Some(i) = line.find("err rx=") {
            let f = fields(&line[i + 4..]);
            if let (Some(rx), Some(tx)) = (f_int(&f, "rx"), f_int(&f, "tx")) {
                state["audio"]["fifo_errors"] = json!(rx + tx);
            }
        }
        return "state";
    }
    if line.starts_with("AUDIO ") {
        let f = fields(line);
        let a = state["audio"].as_object_mut().unwrap();
        for key in ["ready", "i2cerr", "uptime_ms", "timeout_ms"] {
            if let Some(v) = f_str(&f, key).and_then(|s| s.parse::<u64>().ok()) {
                a.insert(key.into(), json!(v));
            }
        }
        if let Some(fw) = f_str(&f, "fw") {
            a.insert("firmware".into(), json!(fw));
        }
        return "state";
    }
    if line.starts_with("PRM") {
        if let Ok(pairs) = params::parse_prm(line) {
            let mut p = Map::new();
            let mut raw = Vec::new();
            for (id, v) in &pairs {
                if let Some(d) = params::by_id(*id) {
                    p.insert(d.name.into(), json!(params::from_value(*id, *v)));
                    raw.push(json!([id, v]));
                }
            }
            if let Some((_, m)) = pairs.iter().find(|(id, _)| *id == 0x01) {
                if let Some(mode) = match m { 1 => Some("a"), 2 => Some("b"), 3 => Some("stereo"), _ => None } {
                    state["ui"]["mode"] = json!(mode);
                }
            }
            if let Some((_, b)) = pairs.iter().find(|(id, _)| *id == 0x02) {
                state["ui"]["bypass"] = json!(*b == 1);
            }
            state["params"] = Value::Object(p);
            state["params_raw"] = Value::Array(raw);
        }
        return "state";
    }
    if line.starts_with("CTL ") {
        let f = fields(line);
        let n = |k: &str| lead_int(f_str(&f, k));
        if let (Some(vol), Some(drive), Some(bass), Some(treble)) = (n("vol"), n("drive"), n("bass"), n("treble")) {
            state["master"] = json!({
                "on": f_str(&f, "on") == Some("1"), "layer": n("layer").unwrap_or(0), "frozen": f_str(&f, "frozen") == Some("1"),
                "volume_db": if vol <= -1200 { Value::Null } else { json!(vol as f64 / 10.0) },
                "drive_db": drive as f64 / 2.0, "bass_db": bass as f64 / 2.0, "treble_db": treble as f64 / 2.0
            });
            return "state";
        }
        return "";
    }
    if line.starts_with("PS ") {
        state["pedal_save"] = Value::Object(fields(line));
        return "state";
    }
    if line.starts_with("SEL ") {
        state["dsp"]["pedal_mode"] = json!(fields(line).get("pedal").and_then(Value::as_str) == Some("1"));
        return "state";
    }
    if line.starts_with("BOOT ") || line.starts_with("BT ") {
        state["boot"] = Value::Object(fields(line));
        return "state";
    }
    if line.starts_with("CODEC ") {
        let parts: Vec<&str> = line.split_whitespace().collect();
        if parts.len() == 22 {
            if let Ok(r) = u8::from_str_radix(parts[5], 16) {
                state["audio"]["input_gain_db"] = json!(((r >> 4) & 15) as i64 * 3 - 6);
                state["audio"]["codec"] = json!(parts[1..].join(" "));
            }
        }
        return "state";
    }
    ""
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn lines() {
        let mut s = new_state();
        assert_eq!(apply_line(&mut s, "MTR in=400000 l=000000 r=7fffff clips=2 gr=-35 gate=1 chg=7"), "meters");
        assert!((s["meters"]["in"].as_f64().unwrap() + 6.0206).abs() < 1e-3);
        assert_eq!(s["meters"]["gr"], json!(-3.5));
        apply_line(&mut s, "PRM 01=3 02=0 10=-6 45=80");
        assert_eq!(s["params"]["a_level"], json!(-0.6));
        assert_eq!(s["ui"]["mode"], json!("stereo"));
        assert_eq!(prm_pairs(&s), vec![(1, 3), (2, 0), (0x10, -6), (0x45, 80)]);
        apply_line(&mut s, "CTL on=1 layer=0 frozen=0 vol=-60 drive=4 bass=-2 treble=0");
        assert_eq!(s["master"]["volume_db"], json!(-6.0));
        apply_line(&mut s, "[a 48k bcp=1 txfse=0] frames=1 err rx=1 tx=2 out=ON route=0 gain=+0dB | peak");
        assert_eq!(s["audio"]["fifo_errors"], json!(3));
        assert_eq!(s["ui"]["muted"], json!(false));
        apply_line(&mut s, r#"IRSLOT {"slot":"a","valid":true,"name":"V30","taps":1024}"#);
        assert_eq!(s["irs"]["0"]["name"], json!("V30"));
    }
}
