# ToneX NAM: desktop editor (Tauri)

A native Windows app for the NAM firmware on the ToneX One, and the editor to use. It replaces the
Python browser app (`deskkit/nam_app.py`), which is **deprecated**: it still works and shares the same
library folder, and stays for developer tools (`cpu_soak.py`) and RAM test loads.

- `core/`: Rust crate `tonex-core`, the pedal protocol and all file formats, byte for byte the
  same as the Python desk kit (`tools/tests/test_app_conformance.py` checks that):
  registry params, capture conversion and upload, cab IR preparation, the 64 KB capture bank with
  its settings record, the status lines, and the pedal worker thread (USB CDC, job queue, meters,
  spectrum).
- `src-tauri/`: the window, Tauri commands and events (`state`, `meters`, `spectrum`).
- `ui/`: plain HTML/CSS/ES modules, no build step. `ui/js/mock.js` is a demo pedal, used when the page
  runs outside Tauri, so the UI can be previewed in any browser:
  `python3 -m http.server -d app/ui 18931`, then open `http://127.0.0.1:18931/?sel=eq`
  (`?device=absent|tonex`, `?page=library|pedal`, `?sel=amp|cab|gate|comp|rev|in|out`).

## Using it

![Rig page](../docs/app/rig.png)

| EQ | Library | Pedal |
|---|---|---|
| ![EQ page](../docs/app/eq.png) | ![Library page](../docs/app/library.png) | ![Pedal page](../docs/app/pedal.png) |

To retake these: serve `app/ui` (above) and screenshot `?sel=amp`, `?sel=eq` (a 1440×1190 window),
`?page=library` and `?page=pedal` at 1440×900.

| Page | What's there |
|---|---|
| **Rig** | The signal chain as a pedalboard: Input → Gate → Comp → [EQ] → Amp A/B → Cab A/B → [EQ] → Reverb → Output. Click a block to edit it below; its light switches it on or off; drag the EQ block to move it before or after the amps. Amps in standby (mode A or B) are dimmed. |
| **EQ** | A live analyzer: grey = the sound going into the EQ, blue = what comes out, white = the EQ curve. Drag the dots (or draw across the bands); drag LC / HC sideways; double-click to reset. Faders below do the same. |
| **Library** | Drop `.nam` captures and `.wav` IRs anywhere in the window; load into A/B with one click; rename (double-click) or delete. |
| **Pedal** | The pedal's own knobs live (layer, freeze), Save settings / Save amps, system info, reset effects, switch to ToneX, and the controls cheatsheet (`docs/GESTURES.md`). |

Top bar: mode (A, B, A + B stereo), Bypass, Mute and **Save to pedal**: *Save settings* is instant (the
pedal's own settings log); *Save amps, cab IRs and settings* runs the desk kit's
`flash_install.py --capture-bank` (about 3 minutes; it writes only the capture-bank region, no
firmware). A dot on the Save button means unsaved changes.

## Requirements on the PC

- Windows 10/11 with WebView2 (the installer bootstraps it if missing).
- The pedal with the NAM firmware (USB vendor `0xCAFE`); the stock ToneX (`0x1963`) is recognised.
- For **Save amps** only: the kit folder `%USERPROFILE%\tonex` (or `TONEX_KIT`) that the
  installer sets up: `ToneX-NAM-Installer.exe` (which the app runs as `flash-install ...`), the
  flashloader, `fcfb.bin`, `boot-sector-original.bin` and the NAM boot sectors. No Python needed.
  A kit set up by hand works too: `flash_install.py` there plus Python 3.12
  (`%LOCALAPPDATA%\Programs\Python\Python3*` or `TONEX_PYTHON`), used when the exe isn't there.
- Library: `%USERPROFILE%\tonex\nam_library` (`index.json`, shared with the Python app).

Not ported from the Python app: *Start NAM* (RAM test loads). Use `desk_load.py` for those.

## Building

The Windows build is cross-compiled on the Linux server:

```bash
export RUSTUP_HOME=/data-storage/toolchains/rustup CARGO_HOME=/data-storage/toolchains/cargo XWIN_CACHE_DIR=/data-storage/toolchains/xwin-cache PATH=/data-storage/toolchains/bin:/data-storage/toolchains/cargo/bin:$PATH
```

```bash
cd app/src-tauri && cargo tauri build --runner cargo-xwin --target x86_64-pc-windows-msvc
```

Output: `app/target/x86_64-pc-windows-msvc/release/tonex-nam-app.exe` (portable) and
`bundle/nsis/ToneX NAM_<version>_x64-setup.exe` (per-user installer, unsigned).

Tests: `cargo test -p tonex-core` and `python3 -m unittest tools.tests.test_app_conformance`.
