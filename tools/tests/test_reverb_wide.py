"""Host audition: the expanded hall range keeps the neutral path and decay guarantees."""
import test_reverb as baseline


class ReverbWide(baseline.Reverb):
    DEFINES = ['-DRV_MOD_MAX=48u', '-DRV_MOD_LINES=4']
    CHECKSUM = 0x3083273e
