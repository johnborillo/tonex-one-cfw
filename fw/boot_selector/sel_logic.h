/* Boot selector decision logic: pure C, no hardware access, host-testable.
 *
 * The selector lives in the NAM boot-header sector (0x60001000-0x60001FFF), runs from
 * flash (XIP, plaintext) right after the ROM, and decides between ToneX (IK's bootloader,
 * untouched) and a NAM image stored in a free flash range. Recovery never depends on it:
 * holding the footswitch while plugging in latches BOOT_MODE=01 and the ROM starts the USB
 * loader before any flash code runs (verified 2026-11-30).
 *
 * Rules (fail-safe = ToneX):
 *  - IK's own "reboot to USB loader" request (SNVS LPGPR1 = 0xDEADBEE5) -> ToneX path, so
 *    IK's bootloader serves it exactly as on a stock pedal.
 *  - bad/missing config -> ToneX.
 *  - "ToneX next" one-shot flag -> ToneX.
 *  - default ToneX and no "NAM next" flag -> ToneX (state word not written at all).
 *  - failed-boot counter >= max_attempts -> ToneX (counter reset).
 *  - image A valid -> NAM A; else image B valid -> NAM B; else ToneX.
 *  The NAM firmware clears the counter once it has started properly.
 *
 * No function pointers, tables or struct copies: the compiled selector must be
 * position-independent so the exact bytes tested from RAM are the bytes put in flash.
 */
#ifndef SEL_LOGIC_H
#define SEL_LOGIC_H
#include <stdint.h>

#define SEL_CFG_MAGIC    0x3143534Eu   /* "NSC1" */
#define SEL_IMG_MAGIC    0x494D414Eu   /* "NAMI" */
#define SEL_ST_MAGIC     0x5E1C0000u   /* high half of the SNVS state word */
#define SEL_ST_MAGIC_MASK 0xFFFF0000u
#define SEL_IK_LOADER_REQ 0xDEADBEE5u  /* IK bootloader: SNVS LPGPR1 == this -> ROM USB loader */
#define SEL_IMG_HDR_LEN  32u
#define SEL_DTCM_MAX     0x40000u      /* 256 KB DTCM with IK's FlexRAM bank map */

/* SNVS state word: [31:16] magic | [15:8] flags | [7:4] last reason | [3:0] attempts */
#define SEL_F_TONEX_NEXT 0x01u
#define SEL_F_NAM_NEXT   0x02u
#define SEL_ST_FLAGS(s)    (((s) >> 8) & 0xFFu)
#define SEL_ST_REASON(s)   (((s) >> 4) & 0xFu)
#define SEL_ST_ATTEMPTS(s) ((s) & 0xFu)
#define SEL_ST_MAKE(f, r, a) (SEL_ST_MAGIC | (((uint32_t)(f) & 0xFFu) << 8) | (((uint32_t)(r) & 0xFu) << 4) | ((uint32_t)(a) & 0xFu))

enum sel_reason {
  SEL_R_NONE = 0,
  SEL_R_TONEX_DEFAULT = 1,   /* default is ToneX, nothing requested */
  SEL_R_TONEX_REQUEST = 2,   /* "ToneX next" flag */
  SEL_R_TONEX_FAILSAFE = 3,  /* NAM failed to start max_attempts times */
  SEL_R_TONEX_NO_IMAGE = 4,  /* neither NAM image valid */
  SEL_R_TONEX_BAD_CONFIG = 5,
  SEL_R_NAM_A = 6,
  SEL_R_NAM_B = 7,
  SEL_R_TONEX_FAULT = 8,     /* CPU fault or copy check failed inside the selector */
  SEL_R_TONEX_IK_LOADER = 9, /* IK's reboot-to-USB-loader request pending */
};
enum sel_action { SEL_BOOT_TONEX = 0, SEL_BOOT_NAM_A = 1, SEL_BOOT_NAM_B = 2 };

/* 64-byte config block at sector offset 0xF00, CRC-protected. */
typedef struct {
  uint32_t magic;          /* SEL_CFG_MAGIC */
  uint32_t default_mode;   /* 0 = ToneX, 1 = NAM */
  uint32_t max_attempts;   /* 1..15 */
  uint32_t image_a;        /* slot addresses (flash, or RAM for the G4 test build) */
  uint32_t image_b;
  uint32_t slot_len;       /* bytes per slot incl. header */
  uint32_t load_addr;      /* 0x20000000 (DTCM) */
  uint32_t tonex_vectors;  /* IK's vector table, 0x60002000 */
  uint32_t flexram_gpr17;  /* 0xFFFFAAAA (IK's bank map) */
  uint32_t reserved[6];
  uint32_t crc;            /* CRC-32 of the first 60 bytes */
} sel_cfg_t;

/* 32-byte image header at the start of each slot; payload (DTCM image) follows. */
typedef struct {
  uint32_t magic;          /* SEL_IMG_MAGIC */
  uint32_t version;        /* 1 */
  uint32_t load_addr;      /* must equal cfg.load_addr */
  uint32_t length;         /* payload bytes, multiple of 4 */
  uint32_t payload_crc;    /* CRC-32 of the payload */
  uint32_t flags;          /* 0 */
  uint32_t build_id;       /* first 4 bytes of the image sha256, informational */
  uint32_t header_crc;     /* CRC-32 of the first 28 bytes */
} sel_img_hdr_t;

/* Standard CRC-32 (zlib/IEEE), bitwise: no table, so no data references. */
static inline uint32_t sel_crc32(const volatile uint8_t *p, uint32_t n, uint32_t crc) {
  crc = ~crc;
  while (n--) {
    crc ^= *p++;
    for (int k = 0; k < 8; k++) crc = (crc >> 1) ^ (0xEDB88320u & (0u - (crc & 1u)));
  }
  return ~crc;
}

static inline int sel_cfg_valid(const volatile sel_cfg_t *c) {
  if (c->magic != SEL_CFG_MAGIC) return 0;
  if (sel_crc32((const volatile uint8_t *)c, 60, 0) != c->crc) return 0;
  if (c->default_mode > 1u || c->max_attempts < 1u || c->max_attempts > 15u) return 0;
  if (c->slot_len < SEL_IMG_HDR_LEN + 8u || c->slot_len > SEL_IMG_HDR_LEN + SEL_DTCM_MAX) return 0;
  if ((c->image_a | c->image_b | c->load_addr | c->tonex_vectors) & 3u) return 0;
  return 1;
}

static inline int sel_image_valid(const volatile uint8_t *slot, const volatile sel_cfg_t *c) {
  const volatile sel_img_hdr_t *h = (const volatile sel_img_hdr_t *)slot;
  if (h->magic != SEL_IMG_MAGIC || h->version != 1u) return 0;
  if (sel_crc32(slot, 28, 0) != h->header_crc) return 0;
  if (h->load_addr != c->load_addr) return 0;
  uint32_t len = h->length;
  if (len < 8u || (len & 3u) || len > c->slot_len - SEL_IMG_HDR_LEN || len > SEL_DTCM_MAX) return 0;
  const volatile uint32_t *w = (const volatile uint32_t *)(slot + SEL_IMG_HDR_LEN);
  uint32_t sp = w[0], pc = w[1];
  if (sp <= c->load_addr || sp > c->load_addr + SEL_DTCM_MAX || (sp & 7u)) return 0;
  if (!(pc & 1u) || (pc & ~1u) < c->load_addr + 8u || (pc & ~1u) >= c->load_addr + len) return 0;
  return sel_crc32(slot + SEL_IMG_HDR_LEN, len, 0) == h->payload_crc;
}

/* Stage 1: everything decidable without reading the NAM images.
 * Returns a ToneX reason, or SEL_R_NONE when NAM is wanted (then call stage 2).
 * *st is the cleaned state word (magic always set) to write back if sel_should_write(). */
static inline int sel_stage1(int cfg_ok, const volatile sel_cfg_t *c, uint32_t st_in, uint32_t ik_gpr1, uint32_t *st) {
  uint32_t s = (st_in & SEL_ST_MAGIC_MASK) == SEL_ST_MAGIC ? st_in : SEL_ST_MAGIC;
  uint32_t f = SEL_ST_FLAGS(s), a = SEL_ST_ATTEMPTS(s);
  int r;
  if (ik_gpr1 == SEL_IK_LOADER_REQ) { *st = s; return SEL_R_TONEX_IK_LOADER; }
  if (!cfg_ok) r = SEL_R_TONEX_BAD_CONFIG;
  else if (f & SEL_F_TONEX_NEXT) { r = SEL_R_TONEX_REQUEST; f &= ~(SEL_F_TONEX_NEXT | SEL_F_NAM_NEXT); a = 0; }
  else if (c->default_mode != 1u && !(f & SEL_F_NAM_NEXT)) r = SEL_R_TONEX_DEFAULT;
  else if (a >= c->max_attempts) { r = SEL_R_TONEX_FAILSAFE; f &= ~SEL_F_NAM_NEXT; a = 0; }
  else { *st = SEL_ST_MAKE(f, SEL_ST_REASON(s), a); return SEL_R_NONE; }
  *st = SEL_ST_MAKE(f, r, a);
  return r;
}

/* Stage 2: pick an image. Returns the action; updates *st (attempt counted for NAM). */
static inline int sel_stage2(int a_ok, int b_ok, uint32_t *st) {
  uint32_t f = SEL_ST_FLAGS(*st) & ~SEL_F_NAM_NEXT, a = SEL_ST_ATTEMPTS(*st);
  uint32_t na = a < 15u ? a + 1u : 15u;
  if (a_ok) { *st = SEL_ST_MAKE(f, SEL_R_NAM_A, na); return SEL_BOOT_NAM_A; }
  if (b_ok) { *st = SEL_ST_MAKE(f, SEL_R_NAM_B, na); return SEL_BOOT_NAM_B; }
  *st = SEL_ST_MAKE(f, SEL_R_TONEX_NO_IMAGE, 0);
  return SEL_BOOT_TONEX;
}

/* The state word is written only when it already holds our magic or NAM is booting:
 * the plain ToneX-default path leaves SNVS untouched; IK's loader request leaves it alone. */
static inline int sel_should_write(uint32_t st_in, int reason, int action) {
  if (reason == SEL_R_TONEX_IK_LOADER) return 0;
  return action != SEL_BOOT_TONEX || (st_in & SEL_ST_MAGIC_MASK) == SEL_ST_MAGIC;
}
#endif
