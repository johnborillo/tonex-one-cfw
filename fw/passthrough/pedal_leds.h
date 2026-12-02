/* LEDs, pedal control start/stop/tick and console commands, bank command.
 * Part of dsp_transport.h (split out 2026-12-01, no code changes): included once, at this
 * point, inside its TONEX_A2_RUNTIME section; relies on everything declared before it. */
/* LEDs: 12 timer pads, one colour each (mapped 2026-11-30), high = on; QTIMER PWM for levels. */
static const uint8_t DSP_LED_PAD[4][3] = {   /* [left, middle, right, ALT][r, g, b] -> pad index a..l */
  {0, 11, 7}, {6, 9, 10}, {8, 5, 4}, {1, 2, 3} };
#define DSP_LED_LEVEL 140u                    /* brightness 0..255 */
static uint8_t g_led_now[12] = {0xAA,0xAA,0xAA,0xAA,0xAA,0xAA,0xAA,0xAA,0xAA,0xAA,0xAA,0xAA};
static void dsp_led_out(unsigned k, uint8_t level) {
  if (g_led_now[k] == level) return;
  g_led_now[k] = level;
  uint32_t m = 1u << DSP_RC_PADS[k].bit;
  if (level == 0u || level == 255u) {
    qt_pwm(k, 0, 0);                                                 /* timer off, pad -> GPIO */
    if (level) DSP_RC_PADS[k].g->DR |= m; else DSP_RC_PADS[k].g->DR &= ~m;
    DSP_RC_PADS[k].g->GDIR |= m;
    return;
  }
  uint16_t hi = (uint16_t)(15000u * level / 255u);                   /* 10 kHz PWM */
  qt_pwm(k, hi, (uint16_t)(15000u - hi));
}
static void dsp_led_tick(uint32_t now) {
  pc_rgb f[4];
  uint32_t hold = g_fs.stable && !g_fs.hold_fired && !g_fs.alt_seen ? now - g_fs.press_at : 0u;   /* ToneX warning: footswitch alone */
  pc_led_frame(f, g_bank_mode, g_ctl_bypass, g_layer, hold, now);
  pc_flash_apply(&g_flash, f, g_bank_mode, now);
  for (unsigned i = 0; i < 4; i++) {
    const uint8_t c[3] = {f[i].r, f[i].g, f[i].b};
    for (unsigned j = 0; j < 3; j++) dsp_led_out(DSP_LED_PAD[i][j], (uint8_t)(c[j] * DSP_LED_LEVEL / 255u));
  }
}

static void dsp_ctl_start(void) {
  g_control_chg++;
  IOMUXC_SetPinMux(IOMUXC_GPIO_AD_B0_05_GPIO1_IO05, 0U);           /* control supply, as IK's bootloader */
  GPIO1->DR |= 1u << 5; GPIO1->GDIR |= 1u << 5;
  IOMUXC_SetPinMux(IOMUXC_GPIO_AD_B0_04_GPIO1_IO04, 0U); IOMUXC_SetPinConfig(IOMUXC_GPIO_AD_B0_04_GPIO1_IO04, 0x20B0u);
  IOMUXC_SetPinMux(IOMUXC_GPIO_B1_08_GPIO2_IO24, 0U);    IOMUXC_SetPinConfig(IOMUXC_GPIO_B1_08_GPIO2_IO24, 0xD0B0u);
  IOMUXC_SetPinMux(IOMUXC_GPIO_SD_B1_04_GPIO3_IO04, 0U); IOMUXC_SetPinConfig(IOMUXC_GPIO_SD_B1_04_GPIO3_IO04, 0xD0B0u);
  GPIO1->GDIR &= ~(1u << 4); GPIO2->GDIR &= ~(1u << 24); GPIO3->GDIR &= ~(1u << 4);
  for (uint32_t t0 = DWT->CYCCNT; DWT->CYCCNT - t0 < SystemCoreClock / 100u;) {}   /* 10 ms: supply up */
  dsp_adc_init();
  g_layer = PC_LAYER_NORMAL;
  for (unsigned k = 0; k < 4; k++) {               /* power-up: the knobs set the normal layer */
    g_knob[k] = dsp_adc_read(DSP_KNOB_CH[k]);
    g_pick[k].live = true;
    dsp_ctl_apply(k, false);
  }
  g_vol_cur_db = -60.0f;                                           /* soft start: ramp up to the knob */
  g_vol_gain = pc_db_to_gain(g_vol_cur_db);
  uint32_t now = tusb_time_millis_api();
  pc_fs_init(&g_fs, dsp_ctl_footswitch(), now);
  pc_alt_init(&g_altb, dsp_ctl_alt(), now);
  g_ctl_bypass = false;
  g_frozen = false;                                                /* every power-up starts live */
  g_flash.kind = PC_FLASH_NONE;
  g_ctl_on = true;
  dsp_led_tick(now);
}
static void dsp_ctl_stop(void) {
  g_control_chg++;
  g_ctl_on = false; g_vol_gain = 1.0f; g_eq_on = false; g_bass_hd = g_treble_hd = 0; g_a2_trim_hd = 0;
  g_amp_bass_t[0] = g_amp_bass_t[1] = g_amp_treble_t[0] = g_amp_treble_t[1] = 0; g_layer = PC_LAYER_NORMAL;
  g_frozen = false;
}
static void dsp_ctl_tick(uint32_t now) {
  static uint32_t last; static unsigned rr;
  if (!g_ctl_on || (uint32_t)(now - last) < 5u) return;
  last = now;
  bool fs = dsp_ctl_footswitch(), alt = dsp_ctl_alt();
  int ev = pc_fs_step(&g_fs, fs, alt, now);
  if (ev == PC_EV_HOLD) dsp_boot_command('T');                    /* ToneX for this session */
  else if (ev == PC_EV_ALT_HOLD)                                   /* save settings (green / red flashes) */
    pc_flash_start(&g_flash, dsp_ps_gesture_save() == PS_SAVE_OK ? PC_FLASH_SAVED : PC_FLASH_SAVE_FAIL, now);
  else if (ev == PC_EV_ALT_TAP) dsp_ctl_bypass();
  else if (ev == PC_EV_TAP) dsp_ctl_cycle();
  int aev = pc_alt_event(&g_altb, alt, fs, now);
  if (aev == PC_ALT_HOLD) dsp_ctl_freeze(!g_frozen, now);
  else if (aev == PC_ALT_TAP && !g_ctl_bypass && !g_frozen) dsp_ctl_set_layer(pc_next_layer(g_layer, g_bank_mode));
  unsigned k = rr++ & 3u;                                           /* each knob every 20 ms */
  if (pc_knob_accept(&g_knob[k], dsp_adc_read(DSP_KNOB_CH[k]))) {
    if (!g_frozen) dsp_ctl_apply(k, false);
    else if (pc_freeze_moved(&g_freeze_ref[k], g_knob[k]) && g_flash.kind == PC_FLASH_NONE)
      pc_flash_start(&g_flash, PC_FLASH_NUDGE, now);
  }
  float t = g_vol_target_db < -60.0f ? -60.0f : g_vol_target_db, c = g_vol_cur_db;
  if (c < t) c = c + 0.5f > t ? t : c + 0.5f;          /* ramp <= 0.5 dB per 5 ms */
  else if (c > t) c = c - 0.5f < t ? t : c - 0.5f;
  if ((int)(c * 10.0f) != (int)(g_vol_cur_db * 10.0f)) g_control_chg++;
  g_vol_cur_db = c;
  g_vol_gain = (g_vol_target_db <= PC_MUTE_DB && c <= -60.0f) ? 0.0f : pc_db_to_gain(c);
  dsp_led_tick(now);
}
static void dsp_ctl_command(char op) {
  if (op == '1') dsp_ctl_start();
  else if (op == '0') dsp_ctl_stop();
  else if ((op == 'F' || op == 'f') && g_ctl_on) dsp_ctl_freeze(op == 'F', tusb_time_millis_api());   /* tests */
  else if (op == 'S') {
    char line[320];
    int n = snprintf(line, sizeof line, "CTL on=%d layer=%u knobs=%lu/%lu/%lu/%lu vol=%ddB/10 drive=%d bass=%d treble=%d "
                     "ampA=%d/%d/%d/%d ampB=%d/%d/%d/%d mode=%lu bypass=%d fs=%d alt=%d live=%d%d%d%d frozen=%d\r\n",
                     g_ctl_on, g_layer, (unsigned long)g_knob[0], (unsigned long)g_knob[1], (unsigned long)g_knob[2], (unsigned long)g_knob[3],
                     (int)(g_vol_cur_db * 10.0f), g_a2_trim_hd, g_bass_hd, g_treble_hd,
                     g_slot_out_t[0], g_slot_in_t[0], g_amp_bass_t[0], g_amp_treble_t[0],      /* 0.1 dB */
                     g_slot_out_t[1], g_slot_in_t[1], g_amp_bass_t[1], g_amp_treble_t[1], (unsigned long)g_bank_mode,
                     g_ctl_bypass, dsp_ctl_footswitch(), dsp_ctl_alt(), g_pick[0].live, g_pick[1].live, g_pick[2].live, g_pick[3].live, g_frozen);
    dsp_cdc_room((uint32_t)n); tud_cdc_write(line, (uint32_t)n); tud_cdc_write_flush();
  }
}

static void dsp_bank_command(char src) {
  if (src != 'L' && src != 'R') return;
  int r = dsp_bank_load(src == 'L' ? DSP_BANK_FLASH : DSP_BANK_RAM_TEST);
  static const char *const names[] = {"ok", "empty", "header", "entry", "mode"};
  static const char *const ir_names[] = {"ok", "empty", "header", "bank", "entry"};
  if (r != A2_BANK_OK) g_ir_bank_result = -1;                      /* the IRs were not looked at */
  char line[128];
  int n = snprintf(line, sizeof line, "BANK src=%s result=%s mode=%lu count=%lu irs=%s\r\n", src == 'L' ? "flash" : "ram",
                   names[r], (unsigned long)g_bank_mode, (unsigned long)g_bank_count,
                   g_ir_bank_result < 0 ? "none" : ir_names[g_ir_bank_result]);
  eeprom_cdc_send(line, (uint32_t)n);
}
