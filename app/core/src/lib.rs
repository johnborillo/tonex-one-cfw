//! ToneX One NAM app core: everything the desktop app does with the pedal, without the UI.
//! Twin of the Python desk kit (deskkit/nam_app.py and friends); payloads are byte-identical
//! (tools/tests/test_app_conformance.py).
pub mod bank;
pub mod capture;
pub mod ir;
pub mod library;
pub mod params;
pub mod pedal;
pub mod state;
