# Runtime A2-Lite captures over USB

Implemented for handoff section 4.1 on 2026-11-30. One RAM firmware image accepts
any validated 48 kHz A2-Lite capture of the supported shape. Replacing weights
needs an upload, not a rebuild. Two slots can be alternatives for mono or a
left/right stereo pair. Slots clear on firmware reload, timeout/reset or power
cycle; there is no persistent install or EEPROM/flash write.

**Attended update:** user-uploaded TF DC30 / Match C30 J stereo pair sounds great
with no clicks/gaps/crackle/lost audio reported. A subsequent input-gain comparison
preferred +6 dB with clean dry audio. See [input results and gain command](2026-11-30-input-calibration.md).
`switch`/`pair` reset that trial analog gain to the 0 dB startup profile; reapply
with `input_gain.py --gain-db 6 --listen` afterward if desired. Explicit active
removal/reconnect listening and longer playing remain open; historical results
below are unchanged.

**Current build:** the later AFK work passed a ten-minute stress test and kept a
small measured headroom improvement. Named runtime ELF SHA256 is
`f24b4cf46fa779b9957ece0cac36336dad114216e8d14df25877edeb66531d69`.
Mono selects ITCM code; stereo selects DTCM code, with about 76.3% maximum
observed stereo block cost in the controlled comparison. It still exceeds the
70% design target. See [stress/headroom evidence](2026-11-30-afk-stress-headroom.md).
The initial-build verification below remains historical evidence for that ELF.

## Build and use

```sh
python3 tools/build_audio.py --dsp-a2 --output /tmp/passthrough-a2runtime.elf
bash tools/pc.sh put /tmp/passthrough-a2runtime.elf
bash tools/pc.sh load --elf passthrough-a2runtime.elf --muted
```

The desktop kit needs `capture_upload.py`, `capture_protocol.py`, `a2_model.py`,
and the existing `desk_load.py`/pyserial. These are installed in home-pc's
`%USERPROFILE%\tonex`. From that directory, use the same Python 3.12 interpreter
as the desk loader:

```sh
python capture_upload.py add left.nam --slot 0
python capture_upload.py add right.nam --slot 1
python capture_upload.py list
python capture_upload.py switch --slot 0
python capture_upload.py pair
python capture_upload.py edit --slot 1 --name "Right capture" --balance-db 3
python capture_upload.py edit --slot 1 --native
python capture_upload.py remove --slot 1
```

`add` commits a new/replacement capture. If that slot is currently processing,
it resumes with the new capture after a protected reset/prewarm. Otherwise,
adding a slot does not select it or enable model audio. `switch` chooses one
slot for mono; `pair` uses slot 0 left and slot 1 right. Both default to muted
measure mode. An empty required slot is rejected. Removing an active capture
falls back to dry processing; removing an inactive capture keeps the other one
running.

For **attended listening**, after adding the captures:

```sh
python capture_upload.py switch --slot 0 --listen
python capture_upload.py pair --listen
```

`--listen` deliberately enables model audio: 48 kHz, ADC input, deferred
processing, fixed −18 dB output gain, input trim retained (default 0 dB). No
per-capture loudness compensation is applied. The two commands above are
alternatives. Mute with `python desk_console.py --mute`. Return to the default
44.1 kHz/dry/muted profile with `python desk_console.py A`, or unplug/reconnect
to boot stock. The default diagnostic timeout is 20 minutes from firmware boot;
`python desk_console.py --timeout-minutes 60` extends it to 60 minutes from boot.

Optional balance is attenuation in integer dB, 0..15; absent means native level.
In mono it applies to both ears; in stereo each slot controls its side. `edit`
retains fields not supplied. `--native` clears optional metadata/settings before
applying any explicitly supplied fields, including source name/hash/loudness.
Loudness metadata is informational. Names are at most 32 printable ASCII
characters. Source SHA256 identifies the uploaded file; when using a previously
exported standalone submodel it differs from the original container's SHA.

Accepted inputs: exact A2-Lite WaveNet shape or its 3-channel submodel in an A2
SlimmableContainer, 1,871 finite float32 weights, exactly 48 kHz. A2-Full gets an
explicit “not supported in real time” error. Other architectures/rates/shapes
are rejected before opening/changing the pedal. General NAM compatibility is
not claimed.

## Wire protocol v1

The console stays text-based except inside framed uploads. Raw frames are
intercepted **before** the console's `!` delimiter. All integers/floats are
little-endian. A host must wait for `ready` before sending the payload. The desktop tool first
requires runtime-slot status, so it never sends a binary header to an older
diagnostic image where U/u has a different meaning.

| Frame | Header | Payload |
|---|---|---|
| Weights | `!U`, ASCII slot `0`/`1`, uint32 length, uint32 CRC32 | Exactly 7,484 bytes: 1,871 kernel-order float32 values |
| Metadata | `!u`, ASCII slot, uint32 length, uint32 CRC32 | Exactly 72 bytes, layout below |

CRC32 is IEEE/zlib CRC32 of the payload. A valid header gets
`UPLOAD slot=0 kind=U ready crc=...`; completion gets `... ok crc=...`.
Errors are `slot`, `length`, `crc`, `nonfinite`, `metadata`, `timeout`,
`disconnected`, or `unavailable`. The `ready` CRC is not a checksum verdict.
The payload verdict's CRC is checked by the host. SHA256 is host-computed source
metadata, not a device-computed digest or authentication check.

Metadata: version byte `1`, presence flags byte, balance byte, reserved zero;
32 bytes name (zero-padded); 32 bytes source SHA256; float32 loudness.
Flags: name=1, SHA=2, loudness=4, balance=8. Omitted fields initialize to native/
empty defaults. Name padding/control characters, unknown flags/version, bad
balance and invalid loudness are rejected. Loudness range is −200..+100; the
status represents it as integer milli-units.

After a successful weights upload, metadata attaches to that staged capture.
The text command `!sU0A` commits slot 0. Metadata without staged weights is an
edit, committed by `!sU0E`. Invalid metadata invalidates pending weight activation
but leaves the live slot intact. Starting another weights upload replaces the
single pending staging transaction.

| Command | Operation |
|---|---|
| `!sU0A` / `!sU1A` | Commit verified staged capture to that slot |
| `!sU0S` / `!sU1S` | Select a valid slot for mono, reset/prewarm; retains listening state |
| `!sU0X` / `!sU1X` | Remove slot; active removal falls back to dry |
| `!sU0E` / `!sU1E` | Commit verified optional metadata edit |
| `!sULS` | List slots |
| `!sA2N` / `!sA2L` | Selected mono slot: measure / listen |
| `!sA2M` / `!sA2S` | Slots 0/1: stereo measure / listen |

`A2SLOT {json}` status records report validity, active state, optional-field flags,
name, source hash, loudness, balance and weight CRC. Each is below the 512-byte
CDC FIFO limit, including worst-case name escaping. `SLOT slot=0 action=A ok`
acknowledges text actions; specific rejections include `empty`/`not_staged`.

Receiver work is capped at 256 bytes per main-loop pass; USB service continues
between passes. No parsing, CRC, upload waits or copies occur inside SAI/PendSV.
Header/body timeout is 2 seconds without bytes or 10 seconds total, and USB
DTR disconnect aborts reception. After a partial frame, wait for timeout before
sending new commands. A rejected frame cannot activate stale staging data.

Two live arrays plus one staging array occupy 22,452 bytes in ITCM NOLOAD.
Slots boot empty; uninitialized NOLOAD weight bytes are never selected. All use
requires the existing verified FlexRAM bank map. Activation disables model use
through `g_proc_nam=0` while bypass continues, flips the slot/staging pointers,
resets/prewarms the active state with USB serviced per block, then restores model
processing. The audio IRQs remain enabled. No half-written weights reach PendSV.
The prewarm/bypass interval is not a claim of click-free or gapless switching.

`--dsp-a2 MODEL_H` remains available for existing compiled-in images. The default
non-DSP image is unchanged at the loaded-byte level.

## Verification and remaining acceptance

Runtime ELF SHA256:
`1d8493c594499c80f8b2d7b3dec1889d18940244403ec3ca04562fe0ddc8b152`.
Loaded DTCM bytes: 60,688; loaded memory including bss/heap/stack: 74,128.
NOLOAD regions: upper DTCM 128,568/131,072 bytes; ITCM 134,636/261,888 bytes
(first 256 ITCM bytes excluded). The region and relocatable hot-code build checks
pass. An independent rebuild reproduced the entire ELF byte-for-byte.

- 55 host tests pass, including the actual C store/receiver via a native harness:
  CRC, short timeout, disconnect, invalid length/slot/metadata, NaN, embedded
  command bytes, pointer reuse, optional fields and fragmented serial replies.
- The pedal uploaded the demo plus both Matchless submodels; all three single
  captures and the stereo pair match host replay. Seven 4,096-frame captures
  passed the declared 1e-4-of-output-peak limit, including after rejected uploads
  and right-side optional balance. Largest absolute error was 3.39e-7 (balanced
  case); unbalanced cases were ≤1.82e-7.
- Four replacements while stereo processing continued and a 30-second stereo
  dwell: zero late/skipped/unpublished blocks, guard trips, FIFO errors and
  non-finite samples. Maximum observed block 311,407/400,000 cycles (77.85%).
  Observed stack high-water including metadata edit: 2,904/4,096 bytes.
- Bad CRC (with embedded `!q!O1!~44` payload bytes), NaN, short upload, invalid
  header length and invalid slot were rejected on the pedal; the live capture's
  CRC/metadata and reference replay stayed intact. Remove, empty selection and
  reload-clears-slots checks passed.
- Actual CLI add/edit/pair/switch/remove/list commands passed, including a clear
  nonzero exit on empty selection. No model output reached the headphones.
- Recovery image was restored **muted**, default settings/20-minute timeout.
  Normal desk-kit `passthrough.elf` remains the known dry recovery image.

Public reports: `captures/dsp/2026-11-30/a2runtime-1-20261130/` and
`analysis/nam/2026-11-30-runtime/`. Raw captures/logs/model files remain under
ignored `backups/runtime-slots-1-20261130/`, `backups/runtime-cli-20261130/`,
and the existing `fw/dsp/_build/`. Reproducible image/source archive:
`backups/a2-runtime-2026-11-30/`.

**Still open:** attended add/switch/remove listening, switching clicks/gaps,
extended NAM playing and physical reconnect/re-upload workflow. The existing
stereo CPU cost still exceeds the 70% design target; upload support does not
solve that headroom limitation. Input calibration, physical controls and
persistent installation (handoff sections 4.2–4.5) were not started.
