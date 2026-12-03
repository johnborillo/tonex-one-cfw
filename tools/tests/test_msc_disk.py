"""fw/passthrough/msc_disk.c: the USB drive the pedal shows must hold the same bytes as TinyUSB's
template (examples/device/cdc_msc/src/msc_disk.c), which ours replaces only to keep its 8 KB out
of the DTCM image. Both are compiled on the host with a small tusb.h stand-in and read back block
by block through tud_msc_read10_cb; a write then read checks the disk is still writable.
Skipped when TinyUSB has not been fetched (fw/BUILD.md)."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / 'fw/tinyusb/examples/device/cdc_msc/src/msc_disk.c'
OURS = ROOT / 'fw/passthrough/msc_disk.c'

TUSB_H = r'''
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#define CFG_TUD_MSC 1
typedef struct { uint8_t vendor_id[8], product_id[16], product_rev[4]; } scsi_inquiry_resp_t;
enum { SCSI_SENSE_NOT_READY = 2, SCSI_SENSE_ILLEGAL_REQUEST = 5, SCSI_ASC_MEDIUM_NOT_PRESENT = 0x3A,
       SCSI_ASCQ_MEDIUM_NOT_PRESENT = 0 };
static inline bool tud_msc_set_sense(uint8_t lun, uint8_t k, uint8_t a, uint8_t q) { (void)lun; (void)k; (void)a; (void)q; return true; }
'''
MAIN = r'''
#include <stdio.h>
#include "tusb.h"
int32_t tud_msc_read10_cb(uint8_t lun, uint32_t lba, uint32_t offset, void *buffer, uint32_t bufsize);
int32_t tud_msc_write10_cb(uint8_t lun, uint32_t lba, uint32_t offset, uint8_t *buffer, uint32_t bufsize);
void tud_msc_capacity_cb(uint8_t lun, uint32_t *block_count, uint16_t *block_size);
int main(void) {
  uint32_t n; uint16_t size; uint8_t b[512];
  tud_msc_capacity_cb(0, &n, &size);
  if (tud_msc_read10_cb(0, n, 0, b, 512) != -1) return 2;          /* past the end */
  for (uint32_t i = 0; i < n; i++) { if (tud_msc_read10_cb(0, i, 0, b, size) != size) return 3; fwrite(b, 1, size, stdout); }
  memset(b, 0xA5, 512);
  if (tud_msc_write10_cb(0, 5, 0, b, 512) != 512) return 4;
  memset(b, 0, 512);
  if (tud_msc_read10_cb(0, 5, 0, b, 512) != 512 || b[0] != 0xA5 || b[511] != 0xA5) return 5;
  return 0;
}
'''


@unittest.skipUnless(TEMPLATE.is_file() and shutil.which('cc'), 'TinyUSB not fetched or no C compiler')
class MscDisk(unittest.TestCase):
    def disk(self, source):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / 'bsp').mkdir()
            (d / 'bsp/board_api.h').write_text('')
            (d / 'tusb.h').write_text(TUSB_H)
            (d / 'main.c').write_text(MAIN)
            exe = d / 'disk'
            subprocess.run(['cc', '-std=c11', '-Wall', '-Werror', '-I', str(d), str(source), str(d / 'main.c'), '-o', str(exe)],
                           check=True, capture_output=True)
            r = subprocess.run([str(exe)], capture_output=True)
            self.assertEqual(r.returncode, 0, source)
            return r.stdout

    def test_same_bytes_as_template(self):
        ours, theirs = self.disk(OURS), self.disk(TEMPLATE)
        self.assertEqual(len(theirs), 16 * 512)
        self.assertEqual(ours, theirs)
        self.assertEqual(theirs[510:512], b'\x55\xaa')
        self.assertIn(b'README  TXT', theirs)

    def test_only_the_storage_changed(self):
        """Everything after the disk array (the SCSI callbacks) is the template's, apart from the init calls."""
        t, o = TEMPLATE.read_text(), OURS.read_text()
        tail = t[t.index('// Invoked when received SCSI_CMD_INQUIRY'):]
        self.assertEqual(o[o.index('// Invoked when received SCSI_CMD_INQUIRY'):].replace('  msc_disk_init();\n', ''), tail)
        self.assertIn('section("NonCacheable")', o)


if __name__ == '__main__':
    unittest.main()
