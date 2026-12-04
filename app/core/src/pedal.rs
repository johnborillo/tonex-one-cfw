//! The pedal worker: one thread owns the USB serial port, reads the status lines, runs jobs
//! one at a time (twin of nam_app.Pedal). Live edits (parameters, mode, mute, levels) jump the
//! queue; uploads and other long jobs refuse live edits while they write binary frames.
use crate::library::Library;
use crate::state::{self, apply_line};
use crate::{bank, capture, ir, params};
use serde_json::{json, Value};
use std::collections::VecDeque;
use std::io::{Read, Write};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Receiver, Sender};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

pub const VID_NAM: u16 = 0xCAFE;
/// The guided installer (deskkit/tonex_nam_installer.py packed by tools/make_installer.py); it copies
/// itself into the kit folder, and Save amps runs `<it> flash-install ...` (no Python needed).
pub const INSTALLER_EXE: &str = "ToneX-NAM-Installer.exe";
pub const VID_TONEX: u16 = 0x1963;

/// A serial link to the pedal (the real port, or a fake in tests)
pub trait Link: Read + Write + Send {
    fn set_dtr(&mut self, on: bool) -> std::io::Result<()>;
}

/// Finds and opens the pedal (real USB, or a fake in tests and the demo)
pub trait Connector: Send {
    /// which firmware is on USB: Some(VID_NAM), Some(VID_TONEX) or None
    fn scan(&mut self) -> Option<u16>;
    fn open(&mut self) -> Result<Box<dyn Link>, String>;
}

pub struct UsbConnector;

struct SerialLink(Box<dyn serialport::SerialPort>);
impl Read for SerialLink {
    fn read(&mut self, b: &mut [u8]) -> std::io::Result<usize> {
        self.0.read(b)
    }
}
impl Write for SerialLink {
    fn write(&mut self, b: &[u8]) -> std::io::Result<usize> {
        self.0.write(b)
    }
    fn flush(&mut self) -> std::io::Result<()> {
        self.0.flush()
    }
}
impl Link for SerialLink {
    fn set_dtr(&mut self, on: bool) -> std::io::Result<()> {
        self.0.write_data_terminal_ready(on).map_err(std::io::Error::other)
    }
}

pub fn port_for(vid: u16) -> Option<String> {
    serialport::available_ports().ok()?.into_iter().find_map(|p| match p.port_type {
        serialport::SerialPortType::UsbPort(u) if u.vid == vid => Some(p.port_name),
        _ => None,
    })
}

impl Connector for UsbConnector {
    fn scan(&mut self) -> Option<u16> {
        if port_for(VID_NAM).is_some() {
            Some(VID_NAM)
        } else if port_for(VID_TONEX).is_some() {
            Some(VID_TONEX)
        } else {
            None
        }
    }
    fn open(&mut self) -> Result<Box<dyn Link>, String> {
        let name = port_for(VID_NAM).ok_or("NAM firmware not on USB")?;
        let p = serialport::new(&name, 115200).timeout(Duration::from_millis(10)).open().map_err(|e| format!("{name}: {e}"))?;
        let mut l = SerialLink(p);
        l.set_dtr(true).map_err(|e| e.to_string())?;
        Ok(Box::new(l))
    }
}

#[derive(Debug, Clone)]
pub enum Job {
    Mode(String),
    Bypass(bool),
    Mute(bool),
    Output(f64),
    Param(String, f64),
    Amp { slot: usize, input_db: Option<f64>, output_db: Option<f64>, bass_db: Option<f64>, treble_db: Option<f64>, native: bool },
    FxReset,
    SaveSettings,
    /// python: used only when the kit has no ToneX-NAM-Installer.exe (developers' desk kit)
    SaveToPedal { kit: PathBuf, python: Option<PathBuf> },
    LoadSlot { slot: usize, id: String },
    RemoveSlot(usize),
    Rename { id: String, name: String },
    IrLoad { slot: usize, id: String },
    IrRemove(usize),
    IrRename { id: String, name: String },
    BackToTonex,
    Spectrum(bool),
    CalibrateMeasure(f64),
    CalibrateApply(i32),
    Refresh,
}

impl Job {
    fn live(&self) -> bool {
        matches!(self, Job::Mode(_) | Job::Bypass(_) | Job::Mute(_) | Job::Output(_) | Job::Param(..) | Job::Amp { .. } | Job::Spectrum(_) | Job::Refresh)
    }
    fn exclusive(&self) -> bool {
        matches!(self, Job::LoadSlot { .. } | Job::Rename { .. } | Job::RemoveSlot(_) | Job::BackToTonex | Job::SaveToPedal { .. } | Job::IrLoad { .. } | Job::IrRename { .. })
    }
    fn label(&self) -> &'static str {
        match self {
            Job::LoadSlot { .. } => "Uploading capture",
            Job::IrLoad { .. } => "Uploading cab IR",
            Job::SaveToPedal { .. } => "Saving amps to the pedal",
            Job::SaveSettings => "Saving settings on the pedal",
            Job::BackToTonex => "Switching to ToneX",
            Job::Rename { .. } | Job::IrRename { .. } => "Renaming",
            Job::RemoveSlot(_) | Job::IrRemove(_) => "Removing",
            Job::FxReset => "Resetting effects",
            Job::CalibrateMeasure(_) => "Measuring your playing",
            Job::CalibrateApply(_) => "Setting input gain",
            _ => "",
        }
    }
}

pub type Reply = Result<Value, String>;
type Queued = (Job, Sender<Reply>);

/// Where the worker reports: state (no meters), meters, spectrum frames
pub trait Sink: Send + Sync {
    fn state(&self, snapshot: &Value);
    fn meters(&self, meters: &Value);
    fn spectrum(&self, frame: &Value);
}

struct Queues {
    live: VecDeque<Queued>,
    jobs: VecDeque<Queued>,
}

pub struct Pedal {
    queues: Arc<(Mutex<Queues>, std::sync::Condvar)>,
    live_blocked: Arc<AtomicBool>,
    stop: Arc<AtomicBool>,
    pub library: Arc<Library>,
    shared: Arc<Mutex<Value>>,
}

impl Pedal {
    pub fn start(library: Arc<Library>, connector: Box<dyn Connector>, sink: Arc<dyn Sink>) -> Pedal {
        let queues = Arc::new((Mutex::new(Queues { live: VecDeque::new(), jobs: VecDeque::new() }), std::sync::Condvar::new()));
        let live_blocked = Arc::new(AtomicBool::new(false));
        let stop = Arc::new(AtomicBool::new(false));
        let shared = Arc::new(Mutex::new(state::new_state()));
        let mut w = Worker::new(queues.clone(), live_blocked.clone(), stop.clone(), library.clone(), sink, connector, shared.clone());
        std::thread::Builder::new().name("pedal".into()).spawn(move || w.run()).expect("pedal thread");
        Pedal { queues, live_blocked, stop, library, shared }
    }

    /// queue a job; the reply arrives on the receiver
    pub fn submit(&self, job: Job) -> Receiver<Reply> {
        let (tx, rx) = mpsc::channel();
        if job.live() && self.live_blocked.load(Ordering::SeqCst) && !matches!(job, Job::Spectrum(_)) {
            let _ = tx.send(Err("Busy uploading; try again when it finishes".into()));
            return rx;
        }
        let (m, cv) = &*self.queues;
        let mut q = m.lock().unwrap();
        if job.live() {
            q.live.push_back((job, tx));
        } else {
            q.jobs.push_back((job, tx));
        }
        cv.notify_one();
        rx
    }

    pub fn call(&self, job: Job, timeout: Duration) -> Reply {
        self.submit(job).recv_timeout(timeout).map_err(|_| "the pedal did not answer in time".to_string())?
    }

    pub fn snapshot(&self) -> Value {
        let mut s = self.shared.lock().unwrap().clone();
        add_library(&mut s, &self.library);
        s
    }
}

impl Drop for Pedal {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::SeqCst);
        self.queues.1.notify_all();
    }
}

fn add_library(s: &mut Value, lib: &Library) {
    let idx = lib.snapshot();
    s["library"] = idx["captures"].clone();
    s["assigned"] = idx["assigned"].clone();
    s["ir_library"] = idx["irs"].clone();
    s["ir_assigned"] = idx["ir_assigned"].clone();
    s["library_mode"] = idx["mode"].clone();
    s["library_root"] = json!(lib.root.display().to_string());
}

#[derive(Default)]
struct Spx {
    on: bool,
    outstanding: bool,
    asked: Option<Instant>,
    got: Option<Instant>,
    wait_after_none: bool,
    a: Option<(u64, u8, u8, Vec<u8>)>, // seq, pos, eq, bins
}

struct Worker {
    q: Arc<(Mutex<Queues>, std::sync::Condvar)>,
    live_blocked: Arc<AtomicBool>,
    stop: Arc<AtomicBool>,
    lib: Arc<Library>,
    sink: Arc<dyn Sink>,
    connector: Box<dyn Connector>,
    link: Option<Box<dyn Link>>,
    pending: Vec<u8>,
    st: Value,
    shared: Arc<Mutex<Value>>,
    dirty: bool,
    last_state: Instant,
    last_meters: Instant,
    meters_dirty: bool,
    refresh: bool,
    last_prm: Instant,
    last_chg: Option<u64>,
    spx: Spx,
    real_flash: Option<bool>,
    /// asked for the registry before a load on this connection (once: firmware without it never answers)
    prm_asked: bool,
}

fn hexbytes(s: &str) -> Option<Vec<u8>> {
    if s.len() % 2 != 0 {
        return None;
    }
    (0..s.len()).step_by(2).map(|i| u8::from_str_radix(&s[i..i + 2], 16).ok()).collect()
}

impl Worker {
    fn new(
        q: Arc<(Mutex<Queues>, std::sync::Condvar)>,
        live_blocked: Arc<AtomicBool>,
        stop: Arc<AtomicBool>,
        lib: Arc<Library>,
        sink: Arc<dyn Sink>,
        connector: Box<dyn Connector>,
        shared: Arc<Mutex<Value>>,
    ) -> Worker {
        Worker {
            q,
            live_blocked,
            stop,
            lib,
            sink,
            connector,
            link: None,
            pending: Vec::new(),
            st: state::new_state(),
            shared,
            dirty: true,
            last_state: Instant::now() - Duration::from_secs(1),
            last_meters: Instant::now() - Duration::from_secs(1),
            meters_dirty: false,
            refresh: false,
            last_prm: Instant::now(),
            last_chg: None,
            spx: Spx::default(),
            real_flash: None,
            prm_asked: false,
        }
    }

    fn run(&mut self) {
        let mut last_detect = Instant::now() - Duration::from_secs(5);
        while !self.stop.load(Ordering::SeqCst) {
            let job = {
                let (m, _) = &*self.q;
                let mut q = m.lock().unwrap();
                q.live.pop_front().or_else(|| q.jobs.pop_front())
            };
            match job {
                Some((job, reply)) => self.run_job(job, reply),
                None => {
                    if self.link.is_some() {
                        if let Err(e) = self.idle() {
                            self.close();
                            self.set_device("absent", &format!("Pedal disconnected ({e})"));
                        }
                    } else if last_detect.elapsed() > Duration::from_millis(800) {
                        last_detect = Instant::now();
                        self.detect();
                    }
                    if self.link.is_none() {
                        let (m, cv) = &*self.q;
                        let q = m.lock().unwrap();
                        if q.live.is_empty() && q.jobs.is_empty() {
                            let _ = cv.wait_timeout(q, Duration::from_millis(100));
                        }
                    }
                }
            }
            self.publish(false);
        }
    }

    fn run_job(&mut self, job: Job, reply: Sender<Reply>) {
        let exclusive = job.exclusive();
        let label = job.label();
        if exclusive {
            self.live_blocked.store(true, Ordering::SeqCst);
            let (m, _) = &*self.q;
            let drained: Vec<Queued> = m.lock().unwrap().live.drain(..).collect();
            for (j, tx) in drained {
                if matches!(j, Job::Spectrum(_)) {
                    self.spx.on = matches!(j, Job::Spectrum(true));
                    let _ = tx.send(Ok(Value::Null));
                } else {
                    let _ = tx.send(Err("Busy uploading; try again when it finishes".into()));
                }
            }
        }
        if !label.is_empty() {
            self.st["busy"] = json!(label);
            self.st["error"] = Value::Null;
            self.dirty = true;
            self.publish(true);
        }
        let r = self.job(job);
        if let Err(e) = &r {
            self.st["error"] = json!(e);
        }
        self.st["busy"] = Value::Null;
        self.live_blocked.store(false, Ordering::SeqCst);
        self.dirty = true;
        self.publish(true);
        let _ = reply.send(r);
    }

    // ---- state publishing
    fn publish(&mut self, force: bool) {
        if self.meters_dirty && (force || self.last_meters.elapsed() >= Duration::from_millis(33)) {
            self.meters_dirty = false;
            self.last_meters = Instant::now();
            self.sink.meters(&self.st["meters"]);
        }
        if self.dirty && (force || self.last_state.elapsed() >= Duration::from_millis(60)) {
            self.dirty = false;
            self.last_state = Instant::now();
            let mut s = self.st.clone();
            if let Some(o) = s.as_object_mut() {
                o.remove("params_raw");
            }
            *self.shared.lock().unwrap() = s.clone();
            add_library(&mut s, &self.lib);
            self.sink.state(&s);
        }
    }

    fn set_device(&mut self, device: &str, message: &str) {
        if self.st["device"] != json!(device) || self.st["message"] != json!(message) {
            self.st["device"] = json!(device);
            self.st["message"] = json!(message);
            self.dirty = true;
        }
    }

    // ---- serial
    fn close(&mut self) {
        self.link = None;
        self.pending.clear();
        self.refresh = false;
        self.last_chg = None;
        self.spx.outstanding = false;
        if let Some(m) = self.st["meters"].as_object_mut() {
            m.remove("chg");
        }
    }

    fn detect(&mut self) {
        match self.connector.scan() {
            Some(VID_NAM) => match self.connector.open() {
                Ok(l) => {
                    self.link = Some(l);
                    self.st = state::new_state();
                    self.prm_asked = false;
                    self.set_device("nam", "NAM firmware connected");
                    let _ = self.send(&["sULS", "sMT1", "Q", "sPRM", "sBTS", "sCTS"]);
                }
                Err(e) => self.set_device("absent", &format!("USB: {e}")),
            },
            Some(_) => self.set_device("tonex", "Stock ToneX firmware running"),
            None => self.set_device("absent", "Pedal not found on USB"),
        }
    }

    fn send(&mut self, tokens: &[&str]) -> Result<(), String> {
        let s: String = tokens.iter().map(|t| format!("!{t}")).collect();
        self.write(s.as_bytes())
    }

    fn write(&mut self, b: &[u8]) -> Result<(), String> {
        let l = self.link.as_mut().ok_or("the pedal is not connected (NAM firmware not found on USB)")?;
        l.write_all(b).and_then(|_| l.flush()).map_err(|e| format!("USB write: {e}"))
    }

    /// one line (applied to the state), or None when nothing complete arrived
    fn readline(&mut self) -> Result<Option<String>, String> {
        if !self.pending.contains(&b'\n') {
            let mut buf = [0u8; 4096];
            let l = self.link.as_mut().ok_or("not connected")?;
            match l.read(&mut buf) {
                Ok(n) => self.pending.extend_from_slice(&buf[..n]),
                Err(e) if matches!(e.kind(), std::io::ErrorKind::TimedOut | std::io::ErrorKind::WouldBlock | std::io::ErrorKind::Interrupted) => {}
                Err(e) => return Err(format!("USB read: {e}")),
            }
        }
        let Some(i) = self.pending.iter().position(|&c| c == b'\n') else { return Ok(None) };
        let raw: Vec<u8> = self.pending.drain(..=i).collect();
        let line = String::from_utf8_lossy(&raw).trim().to_string();
        if line.is_empty() {
            return Ok(None);
        }
        self.on_line(&line);
        Ok(Some(line))
    }

    fn on_line(&mut self, line: &str) {
        if line.starts_with("SPA ") || line.starts_with("SPB ") || line.starts_with("SPX ") {
            self.on_spectrum(line);
            return;
        }
        match apply_line(&mut self.st, line) {
            "meters" => {
                self.meters_dirty = true;
                if let Some(c) = self.st["meters"]["chg"].as_u64() {
                    if self.last_chg != Some(c) {
                        if self.last_chg.is_some() {
                            self.refresh = true;
                        }
                        self.last_chg = Some(c);
                    }
                }
            }
            "state" => self.dirty = true,
            _ => {}
        }
    }

    fn on_spectrum(&mut self, line: &str) {
        let f = state::fields(line);
        let num = |k: &str| f.get(k).and_then(Value::as_str).and_then(|s| s.parse::<u64>().ok());
        if line.starts_with("SPX ") {
            self.spx.outstanding = false;
            self.spx.got = Some(Instant::now());
            self.spx.wait_after_none = true;
            self.st["firmware_spectrum"] = json!(true);
            self.sink.spectrum(&json!({"none": true, "pos": num("pos")}));
            return;
        }
        let bins = line.split_whitespace().last().and_then(hexbytes).filter(|b| b.len() == 120);
        let (Some(seq), Some(bins)) = (num("seq"), bins) else { return };
        if line.starts_with("SPA ") {
            self.spx.a = Some((seq, num("pos").unwrap_or(1) as u8, num("eq").unwrap_or(0) as u8, bins));
        } else if let Some((sa, pos, eq, a)) = self.spx.a.take() {
            if sa == seq {
                self.spx.outstanding = false;
                self.spx.got = Some(Instant::now());
                self.spx.wait_after_none = false;
                if self.st["firmware_spectrum"] != json!(true) {
                    self.st["firmware_spectrum"] = json!(true);
                    self.dirty = true;
                }
                self.sink.spectrum(&json!({"seq": seq, "pos": pos, "eq": eq, "before": a, "after": bins}));
            }
        }
    }

    fn wait(&mut self, secs: f64, pred: impl Fn(&str) -> bool) -> Result<String, String> {
        let end = Instant::now() + Duration::from_secs_f64(secs);
        while Instant::now() < end {
            if let Some(l) = self.readline()? {
                if pred(&l) {
                    return Ok(l);
                }
            }
            self.publish(false);
        }
        Err("the pedal did not confirm the change".into())
    }

    /// read what has arrived, spectrum requests, refreshes (between jobs only)
    fn idle(&mut self) -> Result<(), String> {
        for _ in 0..40 {
            self.readline()?;
            if !self.pending.contains(&b'\n') {
                break;
            }
        }
        let params_ok = self.params_ok();
        if self.refresh || (params_ok && self.last_chg.is_none() && self.last_prm.elapsed() > Duration::from_secs(1)) {
            self.refresh = false;
            self.last_prm = Instant::now();
            self.send(&["sPRM", "sCTS"])?;
        }
        if self.spx.on {
            let since_ask = self.spx.asked.map_or(Duration::from_secs(9), |t| t.elapsed());
            let since_got = self.spx.got.map_or(Duration::from_secs(9), |t| t.elapsed());
            let gap = if self.spx.wait_after_none { Duration::from_millis(700) } else { Duration::from_millis(90) };
            if (!self.spx.outstanding && since_got >= gap) || (self.spx.outstanding && since_ask > Duration::from_millis(1500)) {
                self.spx.outstanding = true;
                self.spx.asked = Some(Instant::now());
                self.send(&["sSP1"])?;
            }
        }
        Ok(())
    }

    fn params_ok(&self) -> bool {
        self.st["params"].as_object().map_or(false, |o| !o.is_empty())
    }

    /// Drive/level go in 0.1 dB steps through the registry. Right after connecting its list may not
    /// have arrived yet: ask once and wait for it instead of falling back to the half-dB commands.
    fn ensure_params(&mut self, secs: f64) {
        if self.params_ok() || self.prm_asked || self.link.is_none() {
            return;
        }
        self.prm_asked = true;
        if self.send(&["sPRM"]).is_ok() {
            let _ = self.wait(secs, |l| l.starts_with("PRM"));
        }
    }

    /// drive/level/bass/treble tokens for a load: registry when the firmware has it, else half-dB drive/level
    fn load_amp_tokens(&mut self, slot: usize, entry: &serde_json::Map<String, Value>) -> Result<Vec<String>, String> {
        self.ensure_params(1.5);
        let g = |k: &str| Library::amp_value(entry, k);
        if self.params_ok() {
            self.amp_tokens(slot, g("input_db"), g("output_db"), g("bass_db"), g("treble_db"))
        } else {
            Ok(legacy_amp_tokens(slot, g("input_db"), g("output_db"))?.to_vec())
        }
    }

    fn need_params(&self) -> Result<(), String> {
        if self.link.is_none() {
            return Err("the pedal is not connected (NAM firmware not found on USB)".into());
        }
        if !self.params_ok() {
            return Err("this firmware has no parameter registry; update the pedal firmware".into());
        }
        Ok(())
    }

    fn wait_params(&mut self, want: &[(u8, i16)], secs: f64) -> Result<String, String> {
        let want = want.to_vec();
        self.wait(secs, move |l| l.starts_with("PRM") && params::parse_prm(l).map_or(false, |p| want.iter().all(|w| p.contains(w))))
    }

    // ---- capture slots (CaptureClient)
    fn drain(&mut self) -> Result<(), String> {
        for _ in 0..200 {
            if self.readline()?.is_none() && !self.pending.contains(&b'\n') {
                break;
            }
        }
        Ok(())
    }

    fn slots(&mut self) -> Result<Vec<Value>, String> {
        self.drain()?;
        self.send(&["sULS"])?;
        let mut found: [Option<Value>; 2] = [None, None];
        for _ in 0..4 {
            let l = self.wait(8.0, |l| l.starts_with("A2SLOT ")).map_err(|_| "runtime capture slots not detected (firmware without uploads?)".to_string())?;
            let v: Value = serde_json::from_str(&l[7..]).map_err(|_| "invalid slot status")?;
            let s = v["slot"].as_u64().ok_or("invalid slot status")? as usize;
            if s < 2 {
                found[s] = Some(v);
            }
            if found.iter().all(Option::is_some) {
                return Ok(found.into_iter().map(Option::unwrap).collect());
            }
        }
        Err("incomplete runtime-slot listing".into())
    }

    fn frame(&mut self, slot: usize, payload: &[u8], kind: char) -> Result<(), String> {
        let header = capture::frame_header(slot, payload, kind)?;
        self.write(&header)?;
        let pre = format!("UPLOAD slot={slot} kind={kind} ");
        let reply = |w: &mut Worker| w.wait(8.0, |l| l.starts_with(&pre) || l.starts_with("UPLOAD slot=255 "));
        let ready = reply(self)?;
        let parts: Vec<&str> = ready.split_whitespace().collect();
        if parts.len() != 5 || parts[3] != "ready" {
            return Err(format!("upload header rejected: {}", parts.get(3).unwrap_or(&"?")));
        }
        for chunk in payload.chunks(256) {
            self.write(chunk)?;
        }
        let done = reply(self)?;
        let parts: Vec<&str> = done.split_whitespace().collect();
        if parts.len() != 5 || parts[3] != "ok" {
            return Err(format!("upload rejected: {}", parts.get(3).unwrap_or(&"?")));
        }
        let crc = parts[4].strip_prefix("crc=").and_then(|h| u32::from_str_radix(h, 16).ok());
        if crc != Some(crc32fast::hash(payload)) {
            return Err("pedal acknowledged a different CRC".into());
        }
        Ok(())
    }

    fn action(&mut self, slot: usize, action: char) -> Result<String, String> {
        self.send(&[&format!("sU{slot}{action}")])?;
        let pre = format!("SLOT slot={slot} action={action} ");
        let l = self.wait(8.0, |l| l.starts_with(&pre))?;
        if !l.ends_with(" ok") {
            return Err(format!("slot action rejected: {l}"));
        }
        Ok(l)
    }

    // ---- jobs
    fn job(&mut self, job: Job) -> Reply {
        match job {
            Job::Refresh => {
                if self.link.is_some() {
                    self.send(&["sULS", "sPRM", "sCTS", "Q"])?;
                }
                Ok(Value::Null)
            }
            Job::Spectrum(on) => {
                self.spx.on = on;
                if !on && self.link.is_some() {
                    self.spx.outstanding = false;
                    self.send(&["sSP0"])?;
                }
                Ok(Value::Null)
            }
            Job::Param(name, value) => self.job_param(&name, value),
            Job::Mode(mode) => {
                self.need_params()?;
                let v = params::mode_value(&mode).ok_or("mode must be a, b or stereo")?;
                self.job_param("mode", v as f64)?;
                self.lib.set_mode(Some(&mode))?;
                Ok(Value::Null)
            }
            Job::Bypass(on) => self.job_param("bypass", if on { 1.0 } else { 0.0 }),
            Job::Mute(muted) => {
                self.send(&[if muted { "O0" } else { "O1" }])?;
                let want = if muted { "out=muted" } else { "out=ON" };
                self.wait(4.0, |l| l.starts_with("[a ") && l.contains(want))?;
                self.st["ui"]["muted"] = json!(muted);
                Ok(Value::Null)
            }
            Job::Output(db) => {
                let t = output_tokens(db)?;
                self.send(&[&t[0], &t[1]])?;
                self.st["ui"]["output_db"] = json!((db * 2.0).round_ties_even() / 2.0);
                Ok(Value::Null)
            }
            Job::Amp { slot, input_db, output_db, bass_db, treble_db, native } => self.job_amp(slot, input_db, output_db, bass_db, treble_db, native),
            Job::FxReset => {
                self.need_params()?;
                let have = self.st["params"].as_object().cloned().unwrap_or_default();
                let want: Vec<(u8, i16)> = params::PARAMS.iter().filter(|p| (0x20..=0x5B).contains(&p.id) && have.contains_key(p.name)).map(|p| (p.id, p.default)).collect();
                let toks: Vec<String> = want.iter().map(|&(i, v)| params::set_token(i, v)).collect::<Result<_, _>>()?;
                let refs: Vec<&str> = toks.iter().map(String::as_str).collect();
                self.send(&refs)?;
                self.wait_params(&want, 4.0)?;
                Ok(self.st["params"].clone())
            }
            Job::SaveSettings => self.job_save_settings(),
            Job::SaveToPedal { kit, python } => self.job_save_to_pedal(kit, python),
            Job::LoadSlot { slot, id } => self.job_load_slot(slot, &id),
            Job::RemoveSlot(slot) => {
                if slot > 1 {
                    return Err("slot must be A or B".into());
                }
                self.action(slot, 'X')?;
                let t = legacy_amp_tokens(slot, 0.0, 0.0)?;
                self.send(&[&t[0], &t[1]])?;
                self.lib.assign(slot, None)?;
                self.slots()?;
                let m = self.st["ui"]["mode"].as_str().unwrap_or("").to_string();
                if m == "stereo" || m == ["a", "b"][slot] {
                    self.st["ui"]["mode"] = Value::Null;
                }
                Ok(Value::Null)
            }
            Job::Rename { id, name } => {
                self.lib.rename(&id, &name)?;
                if self.link.is_none() {
                    return Ok(Value::Null);
                }
                let assigned = self.lib.assigned();
                for (slot, a) in assigned {
                    if a == id {
                        let old = self.slots()?[slot].clone();
                        if old["valid"] == json!(true) {
                            let flags = old["flags"].as_u64().unwrap_or(0);
                            let meta = capture::encode_metadata(&capture::Metadata {
                                name: Some(name.trim().to_string()),
                                sha256: (flags & 2 != 0).then(|| old["sha256"].as_str().unwrap_or("").to_string()),
                                loudness: (flags & 4 != 0).then(|| old["loudness_milli"].as_f64().unwrap_or(0.0) / 1000.0),
                                balance_db: (flags & 8 != 0).then(|| old["balance_db"].as_u64().unwrap_or(0) as u8),
                            })?;
                            self.frame(slot, &meta, 'u')?;
                            self.action(slot, 'E')?;
                        }
                    }
                }
                self.slots()?;
                Ok(Value::Null)
            }
            Job::IrLoad { slot, id } => self.job_ir_load(slot, &id),
            Job::IrRemove(slot) => {
                if slot > 1 {
                    return Err("IR slot must be A or B".into());
                }
                self.irs_ok()?;
                let side = ["a", "b"][slot];
                self.send(&[&format!("sU{side}X")])?;
                let pre = format!("IRSLOT slot={side} action=X ");
                let l = self.wait(6.0, |l| l.starts_with(&pre))?;
                if !l.ends_with(" ok") {
                    return Err(format!("IR not removed: {l}"));
                }
                self.lib.assign_ir(slot, None)?;
                self.send(&["sULS"])?;
                self.st["captures_changed"] = json!(true);
                Ok(Value::Null)
            }
            Job::IrRename { id, name } => {
                self.lib.rename_ir(&id, &name)?;
                if self.link.is_some() && self.st["firmware_irs"] == json!(true) {
                    for (slot, a) in self.lib.assigned_irs() {
                        if a == id {
                            self.job_ir_load(slot, &id)?;
                        }
                    }
                }
                Ok(Value::Null)
            }
            Job::BackToTonex => self.job_back_to_tonex(),
            Job::CalibrateMeasure(secs) => self.job_cal_measure(secs),
            Job::CalibrateApply(db) => self.job_cal_apply(db),
        }
    }

    fn job_param(&mut self, name: &str, value: f64) -> Reply {
        self.need_params()?;
        let (id, v) = params::to_value(name, value)?;
        // the pedal's PRM report lists only the parameters its firmware has: refuse the rest at
        // once instead of waiting 4 s for a reply that cannot come (and queueing behind it)
        // only the EQ and cab IR families depend on the firmware build; mode/bypass are not always
        // in the report (no mode is chosen right after Start NAM)
        let gated = name.starts_with("eq_") || name.starts_with("ir_");
        if gated && !self.st["params"].as_object().map_or(true, |o| o.contains_key(name)) {
            let what = if name.starts_with("eq_") { "EQ" } else if name.starts_with("ir_") { "cab IR" } else { name };
            return Err(format!("the firmware on the pedal has no {what} yet: install the EQ/IR firmware first"));
        }
        self.send(&[&params::set_token(id, v)?])?;
        self.wait_params(&[(id, v)], 4.0).map_err(|_| {
            if name == "mode" {
                "the pedal did not switch: that mode needs a capture loaded in each amp it uses".to_string()
            } else {
                format!("the pedal did not accept {name} = {value}")
            }
        })?;
        Ok(self.st["params"].clone())
    }

    fn amp_tokens(&self, slot: usize, input_db: f64, output_db: f64, bass_db: f64, treble_db: f64) -> Result<Vec<String>, String> {
        let side = ["a", "b"][slot];
        let mut out = Vec::new();
        for (k, v) in [("drive", input_db), ("level", output_db), ("bass", bass_db), ("treble", treble_db)] {
            let (id, x) = params::to_value(&format!("{side}_{k}"), v)?;
            out.push(params::set_token(id, x)?);
        }
        Ok(out)
    }

    fn job_amp(&mut self, slot: usize, input_db: Option<f64>, output_db: Option<f64>, bass_db: Option<f64>, treble_db: Option<f64>, native: bool) -> Reply {
        self.need_params()?;
        if slot > 1 {
            return Err("slot must be A or B".into());
        }
        let id = self.lib.assigned().into_iter().find(|(s, _)| *s == slot).map(|(_, id)| id);
        let id = id.ok_or_else(|| format!("load a capture into amp {} first", ["A", "B"][slot]))?;
        self.amp_tokens(slot, input_db.unwrap_or(0.0), output_db.unwrap_or(0.0), bass_db.unwrap_or(0.0), treble_db.unwrap_or(0.0))?; // validate first
        let e = self.lib.set_amp(&id, &[("input_db", input_db), ("output_db", output_db), ("bass_db", bass_db), ("treble_db", treble_db)], native)?;
        let g = |k: &str| Library::amp_value(&e, k);
        let toks = self.amp_tokens(slot, g("input_db"), g("output_db"), g("bass_db"), g("treble_db"))?;
        let refs: Vec<&str> = toks.iter().map(String::as_str).collect();
        self.send(&refs)?;
        let side = ["a", "b"][slot];
        let want: Vec<(u8, i16)> = [("drive", "input_db"), ("level", "output_db"), ("bass", "bass_db"), ("treble", "treble_db")]
            .iter()
            .map(|(k, lk)| params::to_value(&format!("{side}_{k}"), g(lk)))
            .collect::<Result<_, _>>()?;
        self.wait_params(&want, 4.0)?;
        Ok(json!({"slot": slot, "input_db": g("input_db"), "output_db": g("output_db"), "bass_db": g("bass_db"), "treble_db": g("treble_db")}))
    }

    fn job_load_slot(&mut self, slot: usize, id: &str) -> Reply {
        if slot > 1 {
            return Err("slot must be A or B".into());
        }
        if self.link.is_none() {
            return Err("the pedal is not connected (NAM firmware not found on USB)".into());
        }
        let entry = self.lib.get(id)?;
        let amp = self.load_amp_tokens(slot, &entry)?; // checked before uploading anything
        let name = entry.get("name").and_then(Value::as_str).unwrap_or("capture").to_string();
        let c = capture::convert_model(&self.lib.raw(id)?, &name, Some(&name), None)?;
        self.slots()?; // runtime-slot firmware (old images used U/u for other things)
        self.frame(slot, &c.weights, 'U')?;
        self.frame(slot, &c.metadata, 'u')?;
        self.action(slot, 'A')?;
        self.lib.assign(slot, Some(id))?;
        let refs: Vec<&str> = amp.iter().map(String::as_str).collect();
        self.send(&refs)?;
        self.slots()?;
        self.st["captures_changed"] = json!(true);
        if self.st["ui"]["mode"].is_null() && self.params_ok() {
            let mode = ["a", "b"][slot];
            let _ = self.job_param("mode", params::mode_value(mode).unwrap() as f64);
            let _ = self.lib.set_mode(Some(mode));
        }
        Ok(json!({"slot": slot}))
    }

    fn irs_ok(&self) -> Result<(), String> {
        if self.link.is_none() {
            return Err("the pedal is not connected (NAM firmware not found on USB)".into());
        }
        if self.st["firmware_irs"] != json!(true) {
            return Err("this firmware has no cab IRs; update the pedal firmware".into());
        }
        Ok(())
    }

    fn job_ir_load(&mut self, slot: usize, id: &str) -> Reply {
        if slot > 1 {
            return Err("IR slot must be A or B".into());
        }
        let payload = self.lib.ir_payload(id)?;
        self.irs_ok()?;
        let side = ["a", "b"][slot];
        let pre = format!("IRUPLOAD slot={side} ");
        self.write(&ir::frame_header(slot, &payload)?)?;
        let l = self.wait(6.0, |l| l.starts_with(&pre))?;
        if !l.contains(" ready ") {
            return Err(format!("IR upload refused: {l}"));
        }
        for chunk in payload.chunks(256) {
            self.write(chunk)?;
        }
        let l = self.wait(6.0, |l| l.starts_with(&pre))?;
        if !l.contains(" ok ") || !l.ends_with(&format!("crc={:08x}", crc32fast::hash(&payload))) {
            return Err(format!("IR upload failed: {l}"));
        }
        self.send(&[&format!("sU{side}A")])?;
        let pre = format!("IRSLOT slot={side} action=A ");
        let l = self.wait(6.0, |l| l.starts_with(&pre))?;
        if !l.ends_with(" ok") {
            return Err(format!("IR not taken: {l}"));
        }
        self.lib.assign_ir(slot, Some(id))?;
        self.send(&["sULS"])?;
        self.st["captures_changed"] = json!(true);
        Ok(json!({"slot": slot}))
    }

    fn job_save_settings(&mut self) -> Reply {
        self.need_params()?;
        if self.st["captures_changed"] == json!(true) {
            return Err("captures or cab IRs were loaded this session: use Save amps to pedal (it writes captures, IRs and settings)".into());
        }
        let flash = self.real_flash.unwrap_or(self.st["dsp"]["pedal_mode"] == json!(true));
        let toks: &[&str] = if flash { &["sPSA", "sPSF"] } else { &["sPSW"] };
        self.send(toks)?;
        let op = format!("PS op={}", if flash { 'F' } else { 'W' });
        let l = self.wait(10.0, |l| l.starts_with(&op))?;
        let f = state::fields(&l);
        let save = f.get("save").and_then(Value::as_str).unwrap_or("?").to_string();
        if save != "0" {
            let hint = if save == "1" { " (start the pedal normally, from its own flash, so its captures are known)" } else { "" };
            return Err(format!("the pedal could not save its settings (code {save}){hint}"));
        }
        let where_ = if flash { "flash" } else { "test memory (RAM test firmware)" };
        let seq = f.get("seq").and_then(Value::as_str).unwrap_or("?").to_string();
        self.set_device("nam", &format!("Settings saved on the pedal ({where_}), #{seq}"));
        Ok(Value::Object(f))
    }

    fn job_save_to_pedal(&mut self, kit: PathBuf, python: Option<PathBuf>) -> Reply {
        let needed = ["imxrt106x-flashloader.bin", "fcfb.bin", "boot-sector-original.bin"];
        let missing: Vec<&str> = needed.iter().copied().filter(|n| !kit.join(n).exists()).collect();
        if !missing.is_empty() {
            return Err(format!("the kit folder {} is missing {}: run the ToneX NAM installer once", kit.display(), missing.join(", ")));
        }
        // The installer exe (copied into the kit by the installer) runs flash_install itself; else Python + the desk kit.
        let exe = kit.join(INSTALLER_EXE);
        let mut cmd = if exe.exists() {
            let mut c = std::process::Command::new(&exe);
            c.arg("flash-install");
            c
        } else {
            let py = python.ok_or("neither the ToneX NAM installer nor Python was found: run the installer once")?;
            if !kit.join("flash_install.py").exists() {
                return Err(format!("{} has no flash_install.py", kit.display()));
            }
            let mut c = std::process::Command::new(py);
            c.arg(kit.join("flash_install.py"));
            c
        };
        let runner = if exe.exists() { exe.display().to_string() } else { "Python".to_string() };
        let image = bank::from_library(&self.lib, &state::prm_pairs(&self.st))?;
        if bank::entries_summary(&image)?.is_empty() {
            return Err("load a capture into A or B first".into());
        }
        let stamp = chrono::Local::now().format("%Y%m%d-%H%M%S").to_string();
        let mut n = 0;
        while kit.join("pedal-saves").join(format!("{stamp}-{n}")).exists() {
            n += 1;
        }
        let out = kit.join("pedal-saves").join(format!("{stamp}-{n}"));
        std::fs::create_dir_all(&out).map_err(|e| e.to_string())?;
        std::fs::write(out.join("bank.bin"), &image).map_err(|e| e.to_string())?;
        cmd.current_dir(&kit)
            .args(["--flashloader"]).arg(kit.join(needed[0]))
            .args(["--fcfb"]).arg(kit.join(needed[1]))
            .args(["--stock-sector"]).arg(kit.join(needed[2]))
            .args(["--capture-bank"]).arg(out.join("bank.bin"))
            .args(["--out-dir"]).arg(out.join("install"));
        let mut known: Vec<PathBuf> = std::fs::read_dir(&kit).map_err(|e| e.to_string())?.filter_map(|e| e.ok().map(|e| e.path()))
            .filter(|p| p.file_name().and_then(|n| n.to_str()).map_or(false, |n| n.starts_with("boot-sector-nam-") && n.ends_with(".bin"))).collect();
        known.sort();
        for k in known {
            cmd.arg("--known-sector").arg(k);
        }
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
        }
        self.close();
        self.set_device("loading", "Saving amps to the pedal (about 3 minutes, do not unplug)...");
        self.publish(true);
        let res = cmd.output().map_err(|e| format!("could not run {runner} ({e})"))?;
        let stdout = String::from_utf8_lossy(&res.stdout).to_string();
        let log = format!("{stdout}{}", String::from_utf8_lossy(&res.stderr));
        let _ = std::fs::write(out.join("log.txt"), &log);
        if !stdout.contains("INSTALL STEP PASSED") {
            return Err(format!("saving to the pedal failed (boot path untouched); see {}", out.join("log.txt").display()));
        }
        self.st["captures_changed"] = json!(false);
        self.set_device("absent", "Amps saved: the pedal now powers up with them");
        Ok(json!({"saved": out.display().to_string()}))
    }

    fn job_back_to_tonex(&mut self) -> Reply {
        if self.link.is_some() {
            let _ = self.send(&["O0", "sBTT"]);
        }
        self.close();
        let t0 = Instant::now();
        while t0.elapsed() < Duration::from_secs(3) && self.connector.scan() == Some(VID_NAM) {
            std::thread::sleep(Duration::from_millis(250));
        }
        if self.connector.scan() == Some(VID_NAM) {
            if let Ok(mut l) = self.connector.open() {
                let _ = l.write_all(b"!q");
            }
        }
        let t0 = Instant::now();
        while t0.elapsed() < Duration::from_secs(20) {
            if self.connector.scan() == Some(VID_TONEX) {
                self.set_device("tonex", "Stock ToneX firmware running (unplug and replug the pedal for NAM)");
                return Ok(Value::Null);
            }
            std::thread::sleep(Duration::from_millis(250));
        }
        Err("the stock ToneX firmware did not appear on USB".into())
    }

    fn read_codec(&mut self) -> Result<Vec<u8>, String> {
        self.drain()?;
        self.send(&["Q"])?;
        let l = self.wait(4.0, |l| l.starts_with("CODEC "))?;
        let parts: Vec<&str> = l.split_whitespace().collect();
        if parts.len() != 22 {
            return Err("incomplete codec map".into());
        }
        parts[1..].iter().map(|p| u8::from_str_radix(p, 16).map_err(|_| "invalid codec byte".to_string())).collect()
    }

    fn job_cal_measure(&mut self, secs: f64) -> Reply {
        if self.link.is_none() {
            return Err("the pedal is not connected".into());
        }
        let secs = secs.clamp(2.0, 10.0);
        self.send(&["sMT1", "Q"])?;
        self.wait(3.0, |l| l.starts_with("CODEC "))?;
        self.st["calibration"] = json!({"peak": -120.0, "measuring": true});
        self.dirty = true;
        let end = Instant::now() + Duration::from_secs_f64(secs);
        while Instant::now() < end {
            self.readline()?;
            self.publish(false);
        }
        let peak = self.st["calibration"]["peak"].as_f64().unwrap_or(-120.0);
        let current = self.st["audio"]["input_gain_db"].as_i64().unwrap_or(0);
        let rec = recommend_gain(peak, current)?;
        self.st["calibration"] = json!({"peak": peak, "measuring": false, "current_gain_db": current, "recommended_gain_db": rec});
        Ok(self.st["calibration"].clone())
    }

    fn job_cal_apply(&mut self, db: i32) -> Reply {
        if !(-6..=27).contains(&db) || (db + 6) % 3 != 0 {
            return Err("input gain must be -6..27 dB in 3 dB steps".into());
        }
        let listen = self.st["ui"]["muted"] != json!(true);
        let old = self.read_codec()?;
        if old[0] != 0x37 || old[1..4] != [0xfd, 0x1c, 0] || old[11] != 0 {
            return Err("expected verified TDM/48-or-44.1 kHz/input profile; gain unchanged".into());
        }
        if old[4] >> 4 > 11 || old[4] & 15 > 11 {
            return Err("codec currently reports an undefined input gain".into());
        }
        let target = ((((db + 6) / 3) as u8) << 4) | (old[4] & 15);
        self.send(&["O0"])?;
        self.wait(4.0, |l| l.starts_with("[a ") && l.contains("out=muted"))?;
        let r = (|| -> Result<Vec<u8>, String> {
            self.send(&[&format!("W04{target:02x}")])?;
            std::thread::sleep(Duration::from_millis(250));
            let cur = self.read_codec()?;
            let mut exp = old.clone();
            exp[4] = target;
            if cur != exp {
                return Err("codec readback mismatch; rollback requested, output muted".into());
            }
            Ok(cur)
        })();
        if let Err(e) = r {
            let _ = self.send(&["O0", &format!("W04{:02x}", old[4])]);
            return Err(e);
        }
        if listen {
            self.send(&["O1"])?;
            self.wait(4.0, |l| l.starts_with("[a ") && l.contains("out=ON"))?;
        }
        self.st["audio"]["input_gain_db"] = json!(db);
        self.st["calibration"]["applied_gain_db"] = json!(db);
        Ok(json!({"input_gain_db": db, "session_only": true}))
    }
}

/// Output level -> sample gain (-18 or -12 dB) + paired DAC attenuation (0.5 dB steps)
pub fn output_tokens(db: f64) -> Result<[String; 2], String> {
    if !(-40.0..=6.0).contains(&db) {
        return Err("output must be -40..+6 dB".into());
    }
    let db = (db * 2.0).round_ties_even() / 2.0;
    let (sample, dac) = if db <= 0.0 { (-18, db) } else { (-12, db - 6.0) };
    Ok([format!("l{sample:+03}"), format!("v{:02x}", 0x18 + (-2.0 * dac).round_ties_even() as i64)])
}

/// Per-amp drive/level via the half-dB commands (!sE/F, !sG/H), for firmware without the registry
pub fn legacy_amp_tokens(slot: usize, input_db: f64, output_db: f64) -> Result<[String; 2], String> {
    let mut out = [String::new(), String::new()];
    for (i, (letter, db)) in [(["E", "F"][slot], input_db), (["G", "H"][slot], output_db)].into_iter().enumerate() {
        let half = (db * 2.0).round_ties_even();
        if !(-48.0..=48.0).contains(&half) || (half / 2.0 - db).abs() > 1e-9 {
            return Err("per-amp input/output must be -24..+24 dB in 0.5 dB steps".into());
        }
        out[i] = format!("s{letter}{:02x}", half as i64 + 48);
    }
    Ok(out)
}

/// Largest datasheet step (3 dB, -6..+27) keeping the measured loudest peak <= -6 dBFS
pub fn recommend_gain(peak_dbfs: f64, current: i64) -> Result<i64, String> {
    if peak_dbfs <= -45.0 {
        return Err(format!("loudest peak was only {peak_dbfs:.1} dBFS - play your loudest chords during the measurement (or check the cable)"));
    }
    let headroom = -6.0 - peak_dbfs;
    Ok((current + (headroom / 3.0).floor() as i64 * 3).clamp(-6, 27))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn tokens() {
        assert_eq!(output_tokens(0.0).unwrap(), ["l-18".to_string(), "v18".to_string()]);
        assert_eq!(output_tokens(-3.5).unwrap(), ["l-18".to_string(), "v1f".to_string()]);
        assert_eq!(output_tokens(4.0).unwrap(), ["l-12".to_string(), "v1c".to_string()]);
        assert_eq!(legacy_amp_tokens(1, 0.0, -1.5).unwrap(), ["sF30".to_string(), "sH2d".to_string()]);
        assert_eq!(recommend_gain(-20.0, 0).unwrap(), 12);
    }

    /// fake console: answers !sPRM with `prm` (None = firmware without the registry), counts the asks
    struct FakeLink {
        prm: Option<&'static str>,
        out: Vec<u8>,
        asks: Arc<Mutex<usize>>,
    }
    impl Read for FakeLink {
        fn read(&mut self, b: &mut [u8]) -> std::io::Result<usize> {
            let n = self.out.len().min(b.len());
            b[..n].copy_from_slice(&self.out[..n]);
            self.out.drain(..n);
            Ok(n)
        }
    }
    impl Write for FakeLink {
        fn write(&mut self, b: &[u8]) -> std::io::Result<usize> {
            if String::from_utf8_lossy(b).contains("!sPRM") {
                *self.asks.lock().unwrap() += 1;
                if let Some(p) = self.prm {
                    self.out.extend_from_slice(format!("{p}\r\n").as_bytes());
                }
            }
            Ok(b.len())
        }
        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }
    impl Link for FakeLink {
        fn set_dtr(&mut self, _: bool) -> std::io::Result<()> {
            Ok(())
        }
    }
    struct NoUsb;
    impl Connector for NoUsb {
        fn scan(&mut self) -> Option<u16> {
            None
        }
        fn open(&mut self) -> Result<Box<dyn Link>, String> {
            Err("none".into())
        }
    }
    struct NoSink;
    impl Sink for NoSink {
        fn state(&self, _: &Value) {}
        fn meters(&self, _: &Value) {}
        fn spectrum(&self, _: &Value) {}
    }

    fn worker(prm: Option<&'static str>, tag: &str) -> (Worker, Arc<Mutex<usize>>) {
        let dir = std::env::temp_dir().join(format!("tonex-core-test-{tag}-{}", std::process::id()));
        let lib = Arc::new(Library::open(&dir).unwrap());
        let q = Arc::new((Mutex::new(Queues { live: VecDeque::new(), jobs: VecDeque::new() }), std::sync::Condvar::new()));
        let shared = Arc::new(Mutex::new(state::new_state()));
        let mut w = Worker::new(q, Arc::new(AtomicBool::new(false)), Arc::new(AtomicBool::new(false)), lib, Arc::new(NoSink), Box::new(NoUsb), shared);
        let asks = Arc::new(Mutex::new(0));
        w.link = Some(Box::new(FakeLink { prm, out: Vec::new(), asks: asks.clone() }));
        (w, asks)
    }

    #[test]
    fn load_before_registry_arrives_uses_tenths() {
        // Right after connecting, before the PRM answer: a capture saved at 0.1 dB steps still loads.
        let (mut w, asks) = worker(Some("PRM 01=2 02=0 10=0 11=0 12=0 13=0 18=0 19=0 1a=0 1b=0"), "prm");
        let mut e = serde_json::Map::new();
        e.insert("input_db".into(), json!(4.1));
        e.insert("output_db".into(), json!(0.9));
        let t = w.load_amp_tokens(0, &e).unwrap();
        assert_eq!(t[0], params::set_token(0x11, 41).unwrap()); // a_drive +4.1 dB
        assert_eq!(t[1], params::set_token(0x10, 9).unwrap()); // a_level +0.9 dB
        assert_eq!(*asks.lock().unwrap(), 1);
        w.load_amp_tokens(1, &e).unwrap();
        assert_eq!(*asks.lock().unwrap(), 1); // known now: not asked again
    }

    #[test]
    fn firmware_without_registry_is_asked_once() {
        let (mut w, asks) = worker(None, "noprm");
        let mut e = serde_json::Map::new();
        e.insert("input_db".into(), json!(-1.5));
        let t0 = Instant::now();
        assert_eq!(w.load_amp_tokens(1, &e).unwrap(), vec!["sF2d".to_string(), "sH30".to_string()]);
        assert!(t0.elapsed() >= Duration::from_millis(1400));
        let t1 = Instant::now();
        e.insert("input_db".into(), json!(4.1));
        assert!(w.load_amp_tokens(1, &e).is_err()); // half-dB commands cannot take 0.1 dB steps
        assert!(t1.elapsed() < Duration::from_millis(200)); // no second wait
        assert_eq!(*asks.lock().unwrap(), 1);
    }
}
