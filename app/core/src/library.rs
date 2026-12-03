//! The capture and cab IR library on this PC: the same folder and index.json as the Python
//! app (deskkit/nam_app.py Library), so both apps see the same captures, IRs and A/B choices.
//! Default folder: %USERPROFILE%\tonex\nam_library (Windows), ~/tonex/nam_library elsewhere.
use crate::{capture, ir};
use serde_json::{json, Map, Value};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

pub const MAX_UPLOAD_BYTES: usize = 4 * 1024 * 1024;
pub const AMP_KEYS: [&str; 4] = ["input_db", "output_db", "bass_db", "treble_db"];

pub fn default_root() -> PathBuf {
    let home = std::env::var_os("USERPROFILE").or_else(|| std::env::var_os("HOME")).map(PathBuf::from).unwrap_or_else(|| PathBuf::from("."));
    home.join("tonex").join("nam_library")
}

pub struct Library {
    pub root: PathBuf,
    index: Mutex<Value>,
}

fn now() -> String {
    chrono::Local::now().format("%Y-%m-%d %H:%M").to_string()
}

fn check_name(name: &str) -> Result<String, String> {
    let n = name.trim();
    if n.is_empty() || n.len() > 32 || n.chars().any(|c| (c as u32) < 32 || (c as u32) > 126) {
        return Err("name must be 1..32 printable ASCII characters".into());
    }
    Ok(n.to_string())
}

/// Python Path(filename).stem
pub fn stem(filename: &str) -> String {
    let base = filename.rsplit(['/', '\\']).next().unwrap_or(filename);
    match base.rfind('.') {
        Some(i) if i > 0 => base[..i].to_string(),
        _ => base.to_string(),
    }
}

impl Library {
    pub fn open(root: impl AsRef<Path>) -> Result<Library, String> {
        let root = root.as_ref().to_path_buf();
        fs::create_dir_all(&root).map_err(|e| format!("library folder {}: {e}", root.display()))?;
        let mut index: Value = fs::read(root.join("index.json")).ok().and_then(|b| serde_json::from_slice(&b).ok()).unwrap_or_else(|| json!({}));
        if !index.is_object() {
            index = json!({});
        }
        let o = index.as_object_mut().unwrap();
        for (k, v) in [("captures", json!([])), ("assigned", json!({})), ("mode", Value::Null), ("irs", json!([])), ("ir_assigned", json!({}))] {
            if !o.contains_key(k) {
                o.insert(k.into(), v);
            }
        }
        Ok(Library { root, index: Mutex::new(index) })
    }

    fn save(&self, index: &Value) -> Result<(), String> {
        let tmp = self.root.join("index.tmp");
        fs::write(&tmp, serde_json::to_string_pretty(index).unwrap()).map_err(|e| e.to_string())?;
        fs::rename(&tmp, self.root.join("index.json")).map_err(|e| e.to_string())
    }

    /// re-read index.json (another app may have changed it)
    pub fn reload(&self) {
        if let Ok(b) = fs::read(self.root.join("index.json")) {
            if let Ok(v @ Value::Object(_)) = serde_json::from_slice::<Value>(&b) {
                let mut i = self.index.lock().unwrap();
                *i = v;
                let o = i.as_object_mut().unwrap();
                for (k, v) in [("captures", json!([])), ("assigned", json!({})), ("mode", Value::Null), ("irs", json!([])), ("ir_assigned", json!({}))] {
                    if !o.contains_key(k) {
                        o.insert(k.into(), v);
                    }
                }
            }
        }
    }

    pub fn snapshot(&self) -> Value {
        self.index.lock().unwrap().clone()
    }

    fn list_mut<'a>(idx: &'a mut Value, key: &str) -> &'a mut Vec<Value> {
        idx[key].as_array_mut().expect("index list")
    }

    fn find<'a>(list: &'a mut [Value], id: &str) -> Option<&'a mut Map<String, Value>> {
        list.iter_mut().filter_map(Value::as_object_mut).find(|c| c.get("id").and_then(Value::as_str) == Some(id))
    }

    pub fn get(&self, id: &str) -> Result<Map<String, Value>, String> {
        let mut i = self.index.lock().unwrap();
        Self::find(Self::list_mut(&mut i, "captures"), id).cloned().ok_or_else(|| "capture not in library".into())
    }

    pub fn add(&self, raw: &[u8], filename: &str) -> Result<Value, String> {
        if raw.len() > MAX_UPLOAD_BYTES {
            return Err("file too large for a NAM capture".into());
        }
        let st = stem(if filename.is_empty() { "capture.nam" } else { filename });
        let conv = capture::convert_model(raw, &st, None, None)?;
        let sha = capture::sha256_hex(raw);
        let mut i = self.index.lock().unwrap();
        if let Some(c) = Self::list_mut(&mut i, "captures").iter().find(|c| c.get("sha256").and_then(Value::as_str) == Some(&sha)) {
            return Ok(c.clone());
        }
        let id = sha[..12].to_string();
        let safe: String = st.chars().map(|c| if c.is_ascii_alphanumeric() || "._ -".contains(c) { c } else { '_' }).take(60).collect();
        let safe = if safe.is_empty() { "capture".to_string() } else { safe };
        let file = format!("{id}-{safe}.nam");
        fs::write(self.root.join(&file), raw).map_err(|e| e.to_string())?;
        let loudness = serde_json::from_slice::<Value>(raw).ok().and_then(|v| v.get("metadata").and_then(|m| m.get("loudness")).cloned()).unwrap_or(Value::Null);
        let entry = json!({"id": id, "name": conv.name, "file": file, "sha256": sha, "loudness": loudness, "added": now()});
        Self::list_mut(&mut i, "captures").push(entry.clone());
        self.save(&i)?;
        Ok(entry)
    }

    pub fn rename(&self, id: &str, name: &str) -> Result<(), String> {
        let name = check_name(name)?;
        let mut i = self.index.lock().unwrap();
        Self::find(Self::list_mut(&mut i, "captures"), id).ok_or("capture not in library")?.insert("name".into(), json!(name));
        self.save(&i)
    }

    pub fn remove(&self, id: &str) -> Result<(), String> {
        let mut i = self.index.lock().unwrap();
        let list = Self::list_mut(&mut i, "captures");
        let pos = list.iter().position(|c| c.get("id").and_then(Value::as_str) == Some(id)).ok_or("capture not in library")?;
        let entry = list.remove(pos);
        if let Some(a) = i["assigned"].as_object_mut() {
            a.retain(|_, v| v.as_str() != Some(id));
        }
        self.save(&i)?;
        if let Some(f) = entry.get("file").and_then(Value::as_str) {
            let _ = fs::remove_file(self.root.join(f));
        }
        Ok(())
    }

    pub fn raw(&self, id: &str) -> Result<Vec<u8>, String> {
        let e = self.get(id)?;
        fs::read(self.root.join(e["file"].as_str().unwrap_or(""))).map_err(|e| format!("capture file: {e}"))
    }

    pub fn assign(&self, slot: usize, id: Option<&str>) -> Result<(), String> {
        let mut i = self.index.lock().unwrap();
        let a = i["assigned"].as_object_mut().ok_or("bad index")?;
        match id {
            None => {
                a.remove(&slot.to_string());
            }
            Some(id) => {
                a.insert(slot.to_string(), json!(id));
            }
        }
        self.save(&i)
    }

    pub fn assigned(&self) -> Vec<(usize, String)> {
        Self::slots(&self.index.lock().unwrap()["assigned"])
    }

    fn slots(v: &Value) -> Vec<(usize, String)> {
        let mut out: Vec<(usize, String)> = v
            .as_object()
            .map(|o| o.iter().filter_map(|(k, v)| Some((k.parse().ok()?, v.as_str()?.to_string()))).collect())
            .unwrap_or_default();
        out.sort();
        out
    }

    pub fn set_amp(&self, id: &str, values: &[(&str, Option<f64>)], native: bool) -> Result<Map<String, Value>, String> {
        let mut i = self.index.lock().unwrap();
        let e = Self::find(Self::list_mut(&mut i, "captures"), id).ok_or("capture not in library")?;
        if native {
            for k in AMP_KEYS {
                e.remove(k);
            }
        }
        for (k, v) in values {
            if let Some(v) = v {
                e.insert((*k).into(), json!(v));
            }
        }
        let out = e.clone();
        self.save(&i)?;
        Ok(out)
    }

    pub fn amp_value(entry: &Map<String, Value>, key: &str) -> f64 {
        entry.get(key).and_then(Value::as_f64).unwrap_or(0.0)
    }

    pub fn set_mode(&self, mode: Option<&str>) -> Result<(), String> {
        let mut i = self.index.lock().unwrap();
        i["mode"] = mode.map_or(Value::Null, |m| json!(m));
        self.save(&i)
    }

    pub fn mode(&self) -> Option<String> {
        self.index.lock().unwrap()["mode"].as_str().map(str::to_string)
    }

    // --- cab IRs: stored prepared (48 kHz, trimmed, <= 1024 taps, normalised) as NIR1 payloads
    pub fn get_ir(&self, id: &str) -> Result<Map<String, Value>, String> {
        let mut i = self.index.lock().unwrap();
        Self::find(Self::list_mut(&mut i, "irs"), id).cloned().ok_or_else(|| "IR not in library".into())
    }

    pub fn add_ir(&self, raw: &[u8], filename: &str) -> Result<Value, String> {
        if raw.len() > MAX_UPLOAD_BYTES {
            return Err("file too large for an IR".into());
        }
        let st = stem(if filename.is_empty() { "ir.wav" } else { filename });
        let name: String = st.chars().map(|c| if (32..=126).contains(&(c as u32)) { c } else { '_' }).take(32).collect();
        let name = if name.is_empty() { "IR".to_string() } else { name };
        let chans = ir::from_wav(raw)?;
        let sha = capture::sha256_hex(raw);
        let mut i = self.index.lock().unwrap();
        if let Some(c) = Self::list_mut(&mut i, "irs").iter().find(|c| c.get("sha256").and_then(Value::as_str) == Some(&sha)) {
            return Ok(c.clone());
        }
        let id = format!("ir{}", &sha[..10]);
        let payload = ir::encode(&name, &chans)?;
        let file = format!("{id}.nir");
        fs::write(self.root.join(&file), &payload).map_err(|e| e.to_string())?;
        let entry = json!({"id": id, "name": name, "file": file, "sha256": sha, "channels": chans.len(), "taps": chans[0].len(), "added": now()});
        Self::list_mut(&mut i, "irs").push(entry.clone());
        self.save(&i)?;
        Ok(entry)
    }

    /// the upload payload, with the library's current name
    pub fn ir_payload(&self, id: &str) -> Result<Vec<u8>, String> {
        let e = self.get_ir(id)?;
        let blob = fs::read(self.root.join(e["file"].as_str().unwrap_or(""))).map_err(|e| format!("IR file: {e}"))?;
        ir::renamed(&blob, e["name"].as_str().unwrap_or("IR"))
    }

    pub fn rename_ir(&self, id: &str, name: &str) -> Result<(), String> {
        let name = check_name(name)?;
        let mut i = self.index.lock().unwrap();
        Self::find(Self::list_mut(&mut i, "irs"), id).ok_or("IR not in library")?.insert("name".into(), json!(name));
        self.save(&i)
    }

    pub fn remove_ir(&self, id: &str) -> Result<(), String> {
        let mut i = self.index.lock().unwrap();
        let list = Self::list_mut(&mut i, "irs");
        let pos = list.iter().position(|c| c.get("id").and_then(Value::as_str) == Some(id)).ok_or("IR not in library")?;
        let entry = list.remove(pos);
        if let Some(a) = i["ir_assigned"].as_object_mut() {
            a.retain(|_, v| v.as_str() != Some(id));
        }
        self.save(&i)?;
        if let Some(f) = entry.get("file").and_then(Value::as_str) {
            let _ = fs::remove_file(self.root.join(f));
        }
        Ok(())
    }

    pub fn assign_ir(&self, slot: usize, id: Option<&str>) -> Result<(), String> {
        let mut i = self.index.lock().unwrap();
        let a = i["ir_assigned"].as_object_mut().ok_or("bad index")?;
        match id {
            None => {
                a.remove(&slot.to_string());
            }
            Some(id) => {
                a.insert(slot.to_string(), json!(id));
            }
        }
        self.save(&i)
    }

    pub fn assigned_irs(&self) -> Vec<(usize, String)> {
        Self::slots(&self.index.lock().unwrap()["ir_assigned"])
    }

    /// IR frequency response (dB) per channel at `freqs`, for the cab view
    pub fn ir_response(&self, id: &str, freqs: &[f64]) -> Result<Vec<Vec<f64>>, String> {
        let p = self.ir_payload(id)?;
        let d = ir::decode(&p)?;
        Ok(d.data.iter().map(|c| ir::response_db(c, freqs)).collect())
    }
}
