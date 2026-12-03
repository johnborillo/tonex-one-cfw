//! Conformance helper for tools/tests/test_app_conformance.py: runs the Rust conversions on
//! files so the Python test can compare them byte for byte with the desk kit.
//!   tonex-conform capture <model.nam> <name|-> <out-dir>   weights.bin + meta.bin, or "ERR <why>"
//!   tonex-conform ir <file.wav> <name> <out.nir>            NIR1 payload, or "ERR <why>"
//!   tonex-conform bank <library-dir> <params.json> <out>    the Save amps image
//!   tonex-conform tokens                                    output/legacy/registry tokens (one per line)
use std::fs;
use tonex_core::{bank, capture, ir, library::Library, params, pedal};

fn main() {
    let a: Vec<String> = std::env::args().collect();
    let r: Result<(), String> = (|| match a.get(1).map(String::as_str) {
        Some("capture") => {
            let raw = fs::read(&a[2]).map_err(|e| e.to_string())?;
            let stem = tonex_core::library::stem(&a[2]);
            let name = if a[3] == "-" { None } else { Some(a[3].as_str()) };
            let c = capture::convert_model(&raw, &stem, name, None)?;
            fs::write(format!("{}/weights.bin", a[4]), &c.weights).map_err(|e| e.to_string())?;
            fs::write(format!("{}/meta.bin", a[4]), &c.metadata).map_err(|e| e.to_string())?;
            println!("{}", c.name);
            Ok(())
        }
        Some("ir") => {
            let raw = fs::read(&a[2]).map_err(|e| e.to_string())?;
            let chans = ir::from_wav(&raw)?;
            fs::write(&a[4], ir::encode(&a[3], &chans)?).map_err(|e| e.to_string())
        }
        Some("bank") => {
            let lib = Library::open(&a[2])?;
            let p: Vec<(u8, i16)> = serde_json::from_slice(&fs::read(&a[3]).map_err(|e| e.to_string())?).map_err(|e| e.to_string())?;
            fs::write(&a[4], bank::from_library(&lib, &p)?).map_err(|e| e.to_string())
        }
        Some("tokens") => {
            for db in [-40.0, -12.5, -0.5, 0.0, 0.25, 0.75, 3.0, 6.0] {
                println!("{}", pedal::output_tokens(db)?.join(" "));
            }
            for (s, i, o) in [(0, 0.0, 0.0), (1, -1.5, 2.5), (0, 24.0, -24.0)] {
                println!("{}", pedal::legacy_amp_tokens(s, i, o)?.join(" "));
            }
            for p in params::PARAMS {
                println!("{}", params::set_token(p.id, p.min)?);
            }
            Ok(())
        }
        _ => Err("usage: tonex-conform capture|ir|bank|tokens ...".into()),
    })();
    if let Err(e) = r {
        println!("ERR {e}");
        std::process::exit(2);
    }
}
