**Work in progress (2026-12-02, branch `eq-cab-ir`, [plan](2026-12-02-plan-eq-cab-ir.md)):**
spring removed; CPU soak tooling (`deskkit/cpu_soak.py`) ready, the soak itself waits for the
desk PC; settings records v4 (256 B, room for 78 values); EQ module (pre/post, low/high cut,
10 bands) in the firmware and the app, host + QEMU verified, pedal checks pending; cab IRs
(1024 taps, A/B or one amp with a stereo IR, saved in the bank's IR block) in the firmware and the
app, host + QEMU verified, pedal checks pending. CPU: the IRs cost ~9% in two-amp mode (plan
estimate ~3%); the owner keeps the full 1024 taps and that cost, and the soak at 85% has to pass.

**Handed to Codex (2026-12-01):** reverb upgrades + faster/native app: 2026-12-01-codex-handoff-reverb-app.md (private working notes, not published).

**Current focus: sound retune (2026-12-01).** The wider hall and less metallic spring are
implemented and RAM-tested. The user confirmed **"Both are better"**. Hall depth is now
±48 samples with two moving lines: the four-line version exceeded the 70% CPU limit, so the
handoff's first fallback was used. Maximum physical CPU: **68.76% hall / 67.08% spring** with
stereo amps, gate, compressor and physical controls active; zero late/guard/RX/TX errors.
Both effects match host diagnostics exactly on the chip; **168 host tests pass**.
See [EFFECTS.md](EFFECTS.md) for settings, hashes and evidence. Runtime audition settings
were Mod 60%, rate 1.5×, low 1×; registry defaults remain 30%, 1×, 1×. Nothing was saved.

**App progress:** Part B Phase 1 Python responsiveness is implemented and RAM-tested with
the new firmware. Knobs/sliders were confirmed prompt; change-counter readback measured
54.7 ms average / 94 ms maximum at the backend. See [NAM_APP.md](NAM_APP.md).

**Awaiting explicit requests:** commit(s), then a slot A install with `flash_install.py`; no
commits, flash writes, or pushes have been made. Current local prepared image:
`/tmp/nam-a-reverb-retune.bin`, SHA256
`fdb43950805a308421eb8354e89ab881fa0d9adfb000a6e8b507582cb8a09588`.
The earlier `nam-a-hall-live.bin` is superseded. Installed firmware remains the version
recorded in [FLASH_INSTALL_PLAN.md](FLASH_INSTALL_PLAN.md). After an approved install,
verify a power cycle restores settings and update that installed hash. The desk kit's
**Start NAM** still loads its older ELF; connect to the current RAM session for this trial.

**Still to implement:** Part B Phase 2 native Tauri app in `app/`, live control first, then
capture upload with Python byte-vector conformance, then calibration; Mac availability needs
checking before its attended test. Python app remains supported. NAM Full and delay stay shelved.

# Next steps (written 2026-11-30)

State today: the pedal powers up as NAM from flash with your saved stereo amps. The knobs,
footswitch, LEDs and ALT layers work without a PC, and "Back to ToneX" works (app, or footswitch
held 5 s). Recovery is always available: hold the footswitch while plugging in. Details are in
[FLASH_INSTALL_PLAN.md](FLASH_INSTALL_PLAN.md), [CAPTURE_BANK.md](CAPTURE_BANK.md) and
`captures/controls/2026-11-30/`.

## 1. Freeze mode (knob lock), like the ToneX One's safe mode
**Status 2026-12-01: built and host-tested, waiting for a RAM test on the pedal**
(`deskkit/verify_freeze.py`, see 2026-12-01-afk-progress.md (private working notes, not published)).
Decisions taken as proposed below: footswitch keeps working, not kept over a power cycle;
also ALT taps (layer changes) are ignored while frozen.

User spec:
- **Hold ALT for a few seconds** (ToneX One's manual says 3 s for safe mode; start with 3 s).
  The LEDs flash quickly to confirm the pedal is **frozen**.
- While frozen, **knob movements are ignored**. Turning any knob makes the LEDs flash, as a
  signal that the pedal is in freeze mode.
- **Hold ALT again for the same time** to unfreeze. The LEDs flash a few times to confirm.

Notes for the implementation:
- The ALT state machine already treats a press longer than 1.5 s as "not a tap", so a 3 s hold
  event fits cleanly. A short ALT tap (layer change) and ALT + footswitch (bypass) stay as they are.
- On unfreeze, re-arm **pickup** on all knobs so nothing jumps to where the knobs were bumped.
- Footswitch while frozen: proposed to keep working (freeze locks the knobs only, as on the ToneX One).
- Open question: should freeze survive a power cycle? Proposed default: no (every power-up
  starts unfrozen, with the knobs live).
- Host tests for the hold timing and flash patterns, a RAM test on the pedal, then a slot A install.

## 2. Save straight from the pedal
**Status 2026-12-01: gesture decided and built: ALT + footswitch held 2 s = save (green
flashes, red = failed); storage v2 with the parameter registry; RAM dry run staged. Open: the
supervised real-flash write ([EDITOR.md](EDITOR.md)). All gestures: [GESTURES.md](GESTURES.md).** The design changed from "bank v2 with two copies"
to a small settings log beside the bank (captures untouched; see the progress note).

Goal: store per-amp tweaks made on the pedal (ALT layers: level, drive, bass, treble) and the
current mode, so they come back after a power cycle without the PC.
- **Gesture + feedback:** for example, hold ALT + footswitch for 3 s, and the LEDs flash green
  to confirm. To be agreed.
- **Safe writes:** the NAM firmware writes only the capture bank area (0x180000–0x18FFFF),
  through the ROM's NOR flash driver.
  - Two bank copies with a sequence number. Write the new one, verify it, and only then mark
    it current, so a power cut mid-save keeps the previous bank.
  - Never touches the boot sector, the firmware slots, or anything of IK's.
- **Bank format v2:** add per-amp bass/treble (and later freeze or other settings). The
  firmware must still read v1 banks.
- **Audio during the save:** the firmware runs from internal RAM, so audio should keep
  running. Expect at most a short glitch. Measure it.
- This is the first time NAM itself writes flash: host tests, a RAM-only dry run (simulated
  flash), then a supervised test on the pedal.

## 3. App catches up with the pedal
**Status 2026-12-01: editor-style app built** (live per-amp bass/treble, read-back of knob tweaks,
connects to the flash NAM, instant Save settings via the pedal's own log, Save amps also writes
bass/treble). Real-flash self-save waits for the supervised test: [EDITOR.md](EDITOR.md).
- "Save amps to pedal" also stores per-amp bass/treble, and can read back what was tweaked on the pedal.
- The app talks to the NAM that's already running from flash, instead of reloading a RAM copy on "Start NAM".
- A firmware update button (slot A image through the verified installer).
- Optional **+6 dB louder** toggle (native level stays the default).
- Note: app sessions still use the 120-minute diagnostic timeout (that resets the pedal, which
  then boots NAM from flash).

## 4. Start-up glitch: GONE (2026-12-01, DMA install `8987a43e…`: 3/3 clean power-ups, tx=0 rearms=0)
Cause: the USB interrupt ran at priority 0, above the SAI interrupt (1). A USB bus reset (the PC
enumerating the pedal at plug-in, or a driver restart) runs TinyUSB's reset handler (prime spin,
clearing its endpoint table in uncached OCRAM): a ~45 us stall of the SAI interrupt (worst ISR
time 32,300 cycles vs ~3,000 normally). When the SAI interrupt fires the TX FIFO holds only 8
words (24 pre-filled, 16 consumed = 42 us), RX has 83 us: so one TX underrun (`tx=1 rx=0`,
`late=0`) -> guard trip -> clean blip -> re-arm. Reproduced on the old firmware with
`pnputil /restart-device` (1 trip in 3 restarts). Fix (`fw/passthrough/main.c`): SAI priority 0,
USB 2 (PendSV stays 14). RAM test: 18 restarts with the amps running in stereo, 0 errors, 0 trips.
The re-arm stays as a safety net.
**Installed (slot A `4a394ba0…`): partial fix.** First power-up clean (0 errors, no blip); a later
one still blipped, and a second TX underrun happened ~49 s after boot, around a console connect
(`tx=2 guard=2 rearms=2`, re-armed fine). So USB bus resets were one cause, not the only one; the
worst SAI-interrupt time is still ~35k cycles with nothing able to pre-empt it, so something else
(IRQ-masked or SAI-IRQ-disabled windows in thread code?) also exceeds the 42 us TX slack.
User: a short blip at boot is acceptable. The robust fix is DMA for the SAI (the FIFO is then fed
from a RAM ring, so interrupt latency no longer underruns the output): part of the DMA work.
**DMA done (2026-12-01, RAM-tested):** `fw/passthrough/main.c` - two eDMA channels move every SAI word
between the FIFOs and 64-word rings in DTCM; the RX channel interrupts every 32 words (8 frames) and
the unchanged audio code fills the same half of the TX ring, played one ring later. Measured on the
pedal (stereo amps running): survives all-interrupts-off stalls up to 160 us (`!sYnn` test command;
FIFO-only path: ~42 us), fails cleanly at 200 us (counted as `tx=`, guard trips, re-arm); 10 USB
restarts, 0 errors; audio interrupt 3.5k cycles per 8 frames; stereo NAM 62.5% max; user: sounds
normal, A left / B right. Latency +~30 words (~0.16 ms, calculated, not measured). The first build
froze at boot (eDMA touched before its clock gate was on); fixed before this test.

## 5. More captures in flash
The bank area fits about 8 A2-Lite captures (64 KB). Ideas: footswitch or ALT browsing through
presets (the ToneX One uses footswitch + ALT for browsing), with LED colours per preset.

## 6. Smaller ideas
- Noise gate (cheap on the CPU; useful for high-gain captures). Reverb is unlikely: stereo
  A2 already uses about 77% of the processing time.
- Setup mode (ToneX One style: hold ALT about 6 s) for things like footswitch behaviour
  (cycle A/B/stereo vs on/off) and LED brightness.
- Tuner (the ToneX One holds the footswitch for it; ours is taken by "ToneX after 5 s", so
  it would need another gesture).
- Long soak test: a long playing session and many power cycles.

## 7. Before making the repo public (when you decide)
**Status 2026-12-01:** pc.sh moved to env vars / `tools/pc.env`, personal details scrubbed from
tracked files, `LICENSE` added, README drafted. Remaining decisions (history, full-flash
restore, model weights, per-unit data): [PUBLISHING_CHECKLIST.md](PUBLISHING_CHECKLIST.md).

- Move the PC address, username and key name out of `tools/pc.sh` (into environment variables).
- Add a LICENSE (MIT fits TinyUSB/NAM).
- Write a public README: what it is, supported hardware/IK firmware, install and how to undo
  it, the recovery steps, "at your own risk", and "not affiliated with IK Multimedia".
- Commit authors are already set to your GitHub no-reply address.

## 0. Optimisation first (user, 2026-12-01)
Before new effects/features. Kernel options built and proven bit-identical (−26% instructions);
next: run `deskkit/kernel_lab.py` on the pedal, pick the mask, rebuild, listen, install. Then
eDMA for the audio interrupt (follow-up). Details: [OPTIMIZATION.md](OPTIMIZATION.md).
Every change is checked against official NAM: [NAM_CONFORMANCE.md](NAM_CONFORMANCE.md).
Decided (user, 2026-12-01): **NAM Full is shelved**; the target is NAM A2 Lite, and the key
check is pedal Lite == desktop NAM Lite (CHECK 1). Lite-vs-Full (CHECK 2) stays as info only.

## 8. Effects (our own; added 2026-12-01)
**Status 2026-12-01: stereo reverb, gate and compressor verified on the host and QEMU's
Cortex-M7 (~3.2% of the block together), in the firmware off by default, with editor controls;
pedal timing + your listening next. Desktop A/B kit: [AB_LISTENING.md](AB_LISTENING.md).**
[EFFECTS.md](EFFECTS.md). Editor (live edits, instant saves): [EDITOR.md](EDITOR.md).
**User priority (2026-12-01): reverb first, stereo output by default; delay shelved. Then
noise gate / compressor (on the guitar input, before the amp).**
IK's effects can't be ported: their firmware is encrypted, and copying it would be copyright
infringement and block a public release. Writing our own is fine (standard DSP).
Budget per 48 kHz block: stereo A2 ~77 %, mono A2 ~36 %.
- **EQ**: done 2026-12-02 (10 bands + low/high cut, pre or post; [EFFECTS.md](EFFECTS.md)).
- **Cab IRs**: built 2026-12-02 (up to 1024 taps, no latency; [EFFECTS.md](EFFECTS.md)); pedal checks
  and the CPU soak pending.
- **Noise gate / compressor:** envelope follower + gain computer, about 1-3 %. A gate
  pre-amp (before NAM) is the most useful for high gain.
- **Reverb:** a small Schroeder/FDN reverb fits in mono mode; in stereo there is ~20 % left,
  so only a light one, or run it at reduced rate. Delay lines need RAM (~20-60 KB): fine.
- **Delay:** cheap on CPU; 1 s of mono float = 192 KB, so use 16-bit samples or the SDRAM.
- **"VSTs":** plugin binaries can't run (desktop OS + plugin host ABI; the pedal is bare-metal
  with ~1 MB RAM). Porting effect *source code* works: [Faust](https://faust.grame.fr)
  compiles to plain C and has compressor/EQ/reverb libraries. Mind licences (GPL would make
  the whole firmware GPL).
