/* Host unit tests for the boot selector decision logic (sel_logic.h).
 * Build+run: cc -std=c11 -Wall -Wextra -Werror -O1 test_sel_logic.c -o /tmp/t && /tmp/t */
#include <stdio.h>
#include <string.h>
#include "sel_logic.h"

static int fails, checks;
#define CHECK(c) do { checks++; if (!(c)) { fails++; printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #c); } } while (0)

static sel_cfg_t make_cfg(uint32_t def, uint32_t max) {
  sel_cfg_t c; memset(&c, 0, sizeof c);
  c.magic = SEL_CFG_MAGIC; c.default_mode = def; c.max_attempts = max;
  c.image_a = 0x60FC0000u; c.image_b = 0x60FE0000u; c.slot_len = 0x20000u;
  c.load_addr = 0x20000000u; c.tonex_vectors = 0x60002000u; c.flexram_gpr17 = 0xFFFFAAAAu;
  c.crc = sel_crc32((const uint8_t *)&c, 60, 0);
  return c;
}
static void reseal_cfg(sel_cfg_t *c) { c->crc = sel_crc32((const uint8_t *)c, 60, 0); }

static uint8_t slot[0x20000];
static void make_image(uint32_t len) {
  memset(slot, 0xFF, sizeof slot);
  sel_img_hdr_t *h = (sel_img_hdr_t *)slot;
  uint32_t *w = (uint32_t *)(slot + 32);
  for (uint32_t i = 0; i < len / 4; i++) w[i] = 0x9E3779B9u * (i + 1);
  w[0] = 0x20020000u; w[1] = 0x20000401u;
  h->magic = SEL_IMG_MAGIC; h->version = 1; h->load_addr = 0x20000000u; h->length = len;
  h->payload_crc = sel_crc32(slot + 32, len, 0); h->flags = 0; h->build_id = 0x12345678u;
  h->header_crc = sel_crc32(slot, 28, 0);
}
static void reseal_img(void) {
  sel_img_hdr_t *h = (sel_img_hdr_t *)slot;
  h->payload_crc = sel_crc32(slot + 32, h->length, 0);
  h->header_crc = sel_crc32(slot, 28, 0);
}

typedef struct { int action, reason, write; uint32_t st; } run_t;
static run_t run(const sel_cfg_t *c, int cfg_ok, uint32_t st_in, uint32_t ik, int a_ok, int b_ok) {
  run_t r; uint32_t st;
  r.reason = sel_stage1(cfg_ok, c, st_in, ik, &st);
  r.action = SEL_BOOT_TONEX;
  if (r.reason == SEL_R_NONE) { r.action = sel_stage2(a_ok, b_ok, &st); r.reason = (int)SEL_ST_REASON(st); }
  r.write = sel_should_write(st_in, r.reason, r.action);
  r.st = st;
  return r;
}

int main(void) {
  /* CRC-32 check value */
  CHECK(sel_crc32((const uint8_t *)"123456789", 9, 0) == 0xCBF43926u);
  CHECK(sel_crc32((const uint8_t *)"", 0, 0) == 0u);

  /* config validation */
  sel_cfg_t c = make_cfg(0, 2), b;
  CHECK(sel_cfg_valid(&c));
  b = c; b.magic ^= 1; CHECK(!sel_cfg_valid(&b));
  b = c; b.crc ^= 1; CHECK(!sel_cfg_valid(&b));
  b = c; b.image_a ^= 0x100; CHECK(!sel_cfg_valid(&b));            /* field changed, CRC stale */
  b = c; b.default_mode = 2; reseal_cfg(&b); CHECK(!sel_cfg_valid(&b));
  b = c; b.max_attempts = 0; reseal_cfg(&b); CHECK(!sel_cfg_valid(&b));
  b = c; b.max_attempts = 16; reseal_cfg(&b); CHECK(!sel_cfg_valid(&b));
  b = c; b.slot_len = 39; reseal_cfg(&b); CHECK(!sel_cfg_valid(&b));
  b = c; b.slot_len = 32 + 0x40001; reseal_cfg(&b); CHECK(!sel_cfg_valid(&b));
  b = c; b.image_b = 0x60FE0002u; reseal_cfg(&b); CHECK(!sel_cfg_valid(&b));
  b = c; b.tonex_vectors = 0x60002001u; reseal_cfg(&b); CHECK(!sel_cfg_valid(&b));
  b = make_cfg(1, 15); CHECK(sel_cfg_valid(&b));

  /* image validation */
  make_image(0x10000); CHECK(sel_image_valid(slot, &c));
  sel_img_hdr_t *h = (sel_img_hdr_t *)slot; uint32_t *w = (uint32_t *)(slot + 32);
  make_image(0x10000); h->magic ^= 1; h->header_crc = sel_crc32(slot, 28, 0); CHECK(!sel_image_valid(slot, &c));
  make_image(0x10000); h->version = 2; h->header_crc = sel_crc32(slot, 28, 0); CHECK(!sel_image_valid(slot, &c));
  make_image(0x10000); h->header_crc ^= 1; CHECK(!sel_image_valid(slot, &c));
  make_image(0x10000); h->load_addr = 0x20200000u; reseal_img(); CHECK(!sel_image_valid(slot, &c));
  make_image(0x10000); h->length = 4; h->header_crc = sel_crc32(slot, 28, 0); CHECK(!sel_image_valid(slot, &c));
  make_image(0x10000); h->length = 0x10002; reseal_img(); CHECK(!sel_image_valid(slot, &c));
  make_image(0x10000); h->length = 0x20000 - 28; reseal_img(); CHECK(!sel_image_valid(slot, &c)); /* > slot */
  make_image(0x20000 - 32); CHECK(sel_image_valid(slot, &c));                               /* exactly fits */
  make_image(0x10000); slot[32 + 0x8000] ^= 0x40; CHECK(!sel_image_valid(slot, &c));        /* payload flip */
  make_image(0x10000); slot[32 + 0xFFFF] ^= 0x01; CHECK(!sel_image_valid(slot, &c));        /* last byte */
  make_image(0x10000); w[0] = 0x20000000u; reseal_img(); CHECK(!sel_image_valid(slot, &c)); /* SP at base */
  make_image(0x10000); w[0] = 0x20040004u; reseal_img(); CHECK(!sel_image_valid(slot, &c)); /* SP beyond */
  make_image(0x10000); w[0] = 0x2001FFFCu; reseal_img(); CHECK(!sel_image_valid(slot, &c)); /* SP unaligned */
  make_image(0x10000); w[0] = 0x20040000u; reseal_img(); CHECK(sel_image_valid(slot, &c));  /* SP at top */
  make_image(0x10000); w[1] = 0x20000400u; reseal_img(); CHECK(!sel_image_valid(slot, &c)); /* not thumb */
  make_image(0x10000); w[1] = 0x20010001u; reseal_img(); CHECK(!sel_image_valid(slot, &c)); /* past end */
  make_image(0x10000); w[1] = 0x20000005u; reseal_img(); CHECK(!sel_image_valid(slot, &c)); /* in vectors 0..7 */
  memset(slot, 0xFF, sizeof slot); CHECK(!sel_image_valid(slot, &c));                       /* erased flash */
  memset(slot, 0x00, sizeof slot); CHECK(!sel_image_valid(slot, &c));

  sel_cfg_t tx = make_cfg(0, 2), nam = make_cfg(1, 2);
  const uint32_t Z = 0, M = SEL_ST_MAGIC;
  run_t r;
  /* ToneX default, untouched SNVS: ToneX and nothing written */
  r = run(&tx, 1, Z, 0, 1, 1); CHECK(r.action == SEL_BOOT_TONEX && r.reason == SEL_R_TONEX_DEFAULT && !r.write);
  r = run(&tx, 1, 0x12345678u, 0, 1, 1); CHECK(r.action == SEL_BOOT_TONEX && !r.write);   /* foreign value kept */
  r = run(&tx, 1, M, 0, 1, 1); CHECK(r.action == SEL_BOOT_TONEX && r.reason == SEL_R_TONEX_DEFAULT && r.write);
  /* IK loader request wins over everything and writes nothing */
  r = run(&nam, 1, SEL_ST_MAKE(SEL_F_NAM_NEXT, 0, 0), SEL_IK_LOADER_REQ, 1, 1);
  CHECK(r.action == SEL_BOOT_TONEX && r.reason == SEL_R_TONEX_IK_LOADER && !r.write);
  r = run(&nam, 1, Z, 0xDEADBEE4u, 1, 1); CHECK(r.action == SEL_BOOT_NAM_A);               /* only exact value */
  /* bad config */
  r = run(&nam, 0, Z, 0, 1, 1); CHECK(r.action == SEL_BOOT_TONEX && r.reason == SEL_R_TONEX_BAD_CONFIG && !r.write);
  r = run(&nam, 0, M, 0, 1, 1); CHECK(r.action == SEL_BOOT_TONEX && r.write);
  /* NAM-next one-shot with ToneX default */
  r = run(&tx, 1, SEL_ST_MAKE(SEL_F_NAM_NEXT, 0, 0), 0, 1, 1);
  CHECK(r.action == SEL_BOOT_NAM_A && r.write && SEL_ST_FLAGS(r.st) == 0 && SEL_ST_ATTEMPTS(r.st) == 1 && SEL_ST_REASON(r.st) == SEL_R_NAM_A);
  r = run(&tx, 1, r.st, 0, 1, 1); CHECK(r.action == SEL_BOOT_TONEX && r.reason == SEL_R_TONEX_DEFAULT); /* consumed */
  r = run(&tx, 1, SEL_ST_MAKE(SEL_F_NAM_NEXT, 0, 0), 0, 0, 0);
  CHECK(r.action == SEL_BOOT_TONEX && r.reason == SEL_R_TONEX_NO_IMAGE && SEL_ST_FLAGS(r.st) == 0 && r.write);
  /* NAM default: A, B, none */
  r = run(&nam, 1, Z, 0, 1, 1); CHECK(r.action == SEL_BOOT_NAM_A && r.write && SEL_ST_ATTEMPTS(r.st) == 1);
  r = run(&nam, 1, Z, 0, 0, 1); CHECK(r.action == SEL_BOOT_NAM_B && SEL_ST_REASON(r.st) == SEL_R_NAM_B);
  r = run(&nam, 1, Z, 0, 0, 0); CHECK(r.action == SEL_BOOT_TONEX && r.reason == SEL_R_TONEX_NO_IMAGE && SEL_ST_ATTEMPTS(r.st) == 0);
  /* ToneX-next with NAM default: one ToneX boot, clears both one-shots and the counter */
  r = run(&nam, 1, SEL_ST_MAKE(SEL_F_TONEX_NEXT | SEL_F_NAM_NEXT, 0, 1), 0, 1, 1);
  CHECK(r.action == SEL_BOOT_TONEX && r.reason == SEL_R_TONEX_REQUEST && SEL_ST_FLAGS(r.st) == 0 && SEL_ST_ATTEMPTS(r.st) == 0 && r.write);
  r = run(&nam, 1, r.st, 0, 1, 1); CHECK(r.action == SEL_BOOT_NAM_A);
  /* failed-start counter: NAM never clears it -> 2 tries, then ToneX, then tries again */
  uint32_t st = Z; int seq[6];
  for (int i = 0; i < 6; i++) { r = run(&nam, 1, st, 0, 1, 1); seq[i] = r.action; st = r.st; }
  CHECK(seq[0] == SEL_BOOT_NAM_A && seq[1] == SEL_BOOT_NAM_A && seq[2] == SEL_BOOT_TONEX);
  CHECK(seq[3] == SEL_BOOT_NAM_A && seq[4] == SEL_BOOT_NAM_A && seq[5] == SEL_BOOT_TONEX);
  r = run(&nam, 1, SEL_ST_MAKE(0, 0, 2), 0, 1, 1); CHECK(r.reason == SEL_R_TONEX_FAILSAFE && SEL_ST_ATTEMPTS(r.st) == 0);
  /* NAM firmware clearing the counter keeps NAM booting */
  st = Z;
  for (int i = 0; i < 5; i++) { r = run(&nam, 1, st, 0, 1, 1); CHECK(r.action == SEL_BOOT_NAM_A); st = r.st & ~0xFu; }
  /* counter saturates */
  sel_cfg_t n15 = make_cfg(1, 15);
  r = run(&n15, 1, SEL_ST_MAKE(0, 0, 14), 0, 1, 1); CHECK(r.action == SEL_BOOT_NAM_A && SEL_ST_ATTEMPTS(r.st) == 15);
  r = run(&n15, 1, r.st, 0, 1, 1); CHECK(r.reason == SEL_R_TONEX_FAILSAFE);
  /* non-magic garbage behaves as empty state */
  r = run(&nam, 1, 0xFFFFFFFFu, 0, 1, 1); CHECK(r.action == SEL_BOOT_NAM_A && SEL_ST_ATTEMPTS(r.st) == 1 && SEL_ST_FLAGS(r.st) == 0);
  /* every written word carries the magic */
  for (uint32_t s = 0; s < 0x10000u; s += 0x0101u) {
    r = run(&nam, 1, M | s, 0, s & 1, s & 2); CHECK((r.st & SEL_ST_MAGIC_MASK) == SEL_ST_MAGIC);
    r = run(&tx, 1, M | s, 0, s & 1, s & 2); CHECK((r.st & SEL_ST_MAGIC_MASK) == SEL_ST_MAGIC);
  }
  printf("%d checks, %d failures\n", checks, fails);
  return fails != 0;
}
