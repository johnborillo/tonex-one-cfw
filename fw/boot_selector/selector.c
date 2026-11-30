/* Boot selector hardware glue (see sel_logic.h for the rules).
 * Runs from flash XIP right after the ROM. No interrupts, no clocks changed, no USB.
 * Touches only: SNVS LPGPR3 (our state word; LPGPR1 is read to honour IK's loader
 * request), and for NAM boots the FlexRAM bank map + DTCM. */
#include <stdint.h>
#include "sel_logic.h"

#define R32(a) (*(volatile uint32_t *)(a))
#define SNVS_LPGPR1   0x400D4094u   /* IK bootloader: 0xDEADBEE5 = enter ROM USB loader */
#define SNVS_LPGPR3   0x400D409Cu   /* ours; IK's bootloader uses LPGPR1 only. (LPGPR4-7 at
                                       0x400D4110+ do not hold data on this RT1062: tested) */
#define CCM_CCGR5     0x400FC07Cu   /* CG14 snvs_hp, CG15 snvs_lp */
#define SNVS_LPCR     0x400D4038u
#define LPCR_GPR_Z_DIS (1u << 24)   /* keep LP GPRs from being zeroized (power-glitch flag after
                                       power-on); IK's bootloader sets the same bit */
#define GPR16         0x400AC040u
#define GPR17         0x400AC044u
#define SCB_VTOR      0xE000ED08u
#define SEL_CFG_OFFSET 0xA00u       /* config at sector 0xF00; vectors at sector 0x500 */
#define IK_VECTORS_DEFAULT 0x60002000u

void sel_main(uint32_t base) __attribute__((noreturn, used));
void sel_on_fault(uint32_t base) __attribute__((noreturn, used));

static inline void barrier(void) { __asm volatile("dsb\n\tisb" ::: "memory"); }

static void snvs_clock_on(void) {
  uint32_t v = R32(CCM_CCGR5);
  if ((v & 0xF0000000u) != 0xF0000000u) R32(CCM_CCGR5) = v | 0xF0000000u;   /* no write if on */
}

static void state_write(uint32_t st) {
  uint32_t v = R32(SNVS_LPCR);
  if (!(v & LPCR_GPR_Z_DIS)) R32(SNVS_LPCR) = v | LPCR_GPR_Z_DIS;
  R32(SNVS_LPGPR3) = st;
}

static void __attribute__((noreturn)) jump_vectors(uint32_t vt) {
  uint32_t sp = R32(vt), pc = R32(vt + 4u);
  R32(SCB_VTOR) = vt;
  barrier();
  __asm volatile("msr msp, %0\n\tbx %1" :: "r"(sp), "r"(pc) : "memory");
  __builtin_unreachable();
}

static void __attribute__((noreturn)) boot_tonex(const volatile sel_cfg_t *c, int cfg_ok) {
  jump_vectors(cfg_ok ? c->tonex_vectors : IK_VECTORS_DEFAULT);
}

static void __attribute__((noreturn)) boot_nam(const volatile sel_cfg_t *c, uint32_t slot) {
  const volatile sel_img_hdr_t *h = (const volatile sel_img_hdr_t *)slot;
  uint32_t len = h->length, crc = h->payload_crc;
  /* IK's FlexRAM bank map (256 KB DTCM + 256 KB ITCM), as IK's bootloader sets it.
   * Our stack and code are outside FlexRAM (OCRAM2 / flash). */
  R32(GPR17) = c->flexram_gpr17;
  R32(GPR16) = R32(GPR16) | 0x7u;                 /* bank-config from GPR17, ITCM+DTCM on */
  barrier();
  volatile uint32_t *dst = (volatile uint32_t *)c->load_addr;
  const volatile uint32_t *src = (const volatile uint32_t *)(slot + SEL_IMG_HDR_LEN);
  for (uint32_t i = 0; i < len / 4u; i++) dst[i] = src[i];
  barrier();
  if (sel_crc32((const volatile uint8_t *)c->load_addr, len, 0) != crc) {
    uint32_t st = R32(SNVS_LPGPR3);
    state_write(SEL_ST_MAKE(SEL_ST_FLAGS(st), SEL_R_TONEX_FAULT, 0));
    boot_tonex(c, 1);
  }
  jump_vectors(c->load_addr);
}

void sel_main(uint32_t base) {
  const volatile sel_cfg_t *c = (const volatile sel_cfg_t *)(base + SEL_CFG_OFFSET);
  int cfg_ok = sel_cfg_valid(c);
  snvs_clock_on();
  uint32_t st_in = R32(SNVS_LPGPR3), ik = R32(SNVS_LPGPR1), st;
  int reason = sel_stage1(cfg_ok, c, st_in, ik, &st), action = SEL_BOOT_TONEX;
  if (reason == SEL_R_NONE) {
    int a_ok = sel_image_valid((const volatile uint8_t *)c->image_a, c);
    int b_ok = !a_ok && sel_image_valid((const volatile uint8_t *)c->image_b, c);
    action = sel_stage2(a_ok, b_ok, &st);
    reason = (int)SEL_ST_REASON(st);
  }
  if (sel_should_write(st_in, reason, action)) state_write(st);
  if (action == SEL_BOOT_NAM_A) boot_nam(c, c->image_a);
  if (action == SEL_BOOT_NAM_B) boot_nam(c, c->image_b);
  boot_tonex(c, cfg_ok);
}

void sel_on_fault(uint32_t base) {
  const volatile sel_cfg_t *c = (const volatile sel_cfg_t *)(base + SEL_CFG_OFFSET);
  int cfg_ok = sel_cfg_valid(c);
  uint32_t st = R32(SNVS_LPGPR3);
  state_write(SEL_ST_MAKE(SEL_ST_FLAGS(st), SEL_R_TONEX_FAULT, 0));
  boot_tonex(c, cfg_ok);
}
