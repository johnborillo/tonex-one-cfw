## What and why

## Checklist
- [ ] Host tests pass (`python3 -m unittest discover -s tools/tests -p 'test_*.py'`)
- [ ] The firmware builds with no new warnings (`tools/build_audio.py --dsp-a2`), or it's not a firmware change
- [ ] No IK material, flash dumps, keys or per-unit data (EEPROM bytes, serials); no GPL code
- [ ] Effects off: NAM output still bit-identical (conformance), or it's not an audio change
- [ ] New parameters get new IDs (nothing renumbered); old saves still load
- [ ] Docs updated (`docs/…`) where behaviour changed

## Hardware testing
- [ ] Not tested on a pedal (host-only change)
- [ ] RAM test on a pedal (`desk_load.py`): what I checked:
- [ ] Installed (`flash_install.py`): slot A hash, power-cycle result:

CPU (`kernel_lab.py`), if this touches DSP: avg … % / max … % (stereo, effects on)
