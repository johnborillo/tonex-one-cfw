/* Read-only diagnostic for the 16-bit-addressed I2C device observed at 0x53.
 * No EEPROM data-write, page-write, erase, or protection commands exist here.
 * The write-direction phase contains ONLY the two-byte volatile read pointer,
 * followed by repeated START + read, exactly as observed during stock boot.
 * 64 KiB is the address window, not a claim about the physical device capacity.
 */
#ifndef TONEX_EEPROM_READONLY_H
#define TONEX_EEPROM_READONLY_H

#define EEPROM_I2C_ADDR 0x53u
#define EEPROM_CHUNK 64u
#define EEPROM_WINDOW 65536u
#define EEPROM_ERRORS (LPI2C_MSR_NDF_MASK | LPI2C_MSR_ALF_MASK | \
                       LPI2C_MSR_FEF_MASK | LPI2C_MSR_PLTF_MASK)

static bool eeprom_txcmd(uint32_t cmd, uint32_t started) {
  while (!(LPI2C2->MSR & LPI2C_MSR_TDF_MASK)) {
    if ((LPI2C2->MSR & EEPROM_ERRORS) ||
        (uint32_t)(tusb_time_millis_api() - started) > 250u) return false;
  }
  if (LPI2C2->MSR & EEPROM_ERRORS) return false;
  LPI2C2->MTDR = cmd;
  return true;
}

static bool eeprom_read64(uint16_t address, uint8_t *data, uint32_t *status) {
  uint32_t started = tusb_time_millis_api();
  LPI2C2->MCR |= LPI2C_MCR_RRF_MASK | LPI2C_MCR_RTF_MASK;
  LPI2C2->MSR = 0x00007F00u;
  const uint32_t commands[] = {
    LPI2C_MTDR_CMD(4) | (EEPROM_I2C_ADDR << 1),
    LPI2C_MTDR_CMD(0) | (address >> 8),
    LPI2C_MTDR_CMD(0) | (address & 0xffu),
    LPI2C_MTDR_CMD(4) | (EEPROM_I2C_ADDR << 1) | 1u,
    LPI2C_MTDR_CMD(1) | (EEPROM_CHUNK - 1u),
    LPI2C_MTDR_CMD(2),
  };
  for (unsigned k = 0; k < sizeof commands / sizeof commands[0]; k++) {
    if (!eeprom_txcmd(commands[k], started)) goto fail;
  }
  unsigned received = 0;
  for (;;) {
    *status = LPI2C2->MSR;
    if (*status & EEPROM_ERRORS) goto fail;
    while (LPI2C2->MSR & LPI2C_MSR_RDF_MASK) {
      uint32_t value = LPI2C2->MRDR;
      if (!(value & LPI2C_MRDR_RXEMPTY_MASK)) {
        if (received >= EEPROM_CHUNK) goto fail;
        data[received++] = (uint8_t)value;
      }
    }
    if (LPI2C2->MSR & LPI2C_MSR_SDF_MASK) {
      if (received != EEPROM_CHUNK) goto fail;
      LPI2C2->MSR = 0x00007F00u;
      return true;
    }
    if ((uint32_t)(tusb_time_millis_api() - started) > 250u) goto fail;
  }
fail:
  *status = LPI2C2->MSR;
  LPI2C2->MCR |= LPI2C_MCR_RRF_MASK | LPI2C_MCR_RTF_MASK;
  if (!(*status & LPI2C_MSR_ALF_MASK)) LPI2C2->MTDR = LPI2C_MTDR_CMD(2);
  return false;
}

/* Feeds the DSP image's watchdog while a line waits for USB room: one console pass can send
 * several lines, each waiting up to 2 s when the host reads slowly, and at ~90% DSP load those
 * waits added up past the 8 s watchdog (a reset seen in the CPU soak, 2026-12-02). */
#ifndef CDC_WAIT_FEED
#define CDC_WAIT_FEED() ((void)0)
#endif
/* After one line timed out the host is not reading: later lines are dropped at once unless they
 * fit, so a pass that sends many lines waits 2 s once, not 2 s per line. */
static bool g_cdc_stalled;
/* Diagnostics (!sVST LOOP line): longest single send, timeouts, lines dropped while stalled. */
static uint32_t g_cdc_send_max_ms, g_cdc_timeouts, g_cdc_drops;
static bool eeprom_cdc_send_inner(const char *text, uint32_t length);
static bool eeprom_cdc_send(const char *text, uint32_t length) {
  uint32_t t = tusb_time_millis_api();
  bool ok = eeprom_cdc_send_inner(text, length);
  t = tusb_time_millis_api() - t;
  if (t > g_cdc_send_max_ms) g_cdc_send_max_ms = t;
  return ok;
}
static bool eeprom_cdc_send_inner(const char *text, uint32_t length) {
  uint32_t started = tusb_time_millis_api(), sent = 0;
  if (g_cdc_stalled) {
    tud_task();
    if (tud_cdc_write_available() < length) { g_cdc_drops++; return false; }
    g_cdc_stalled = false;                       /* the host drained the buffer again */
  }
  while (sent < length) {
    tud_task();
    CDC_WAIT_FEED();
    if (!tud_cdc_connected()) return false;
    sent += tud_cdc_write(text + sent, length - sent);
    tud_cdc_write_flush();
    if ((uint32_t)(tusb_time_millis_api() - started) > 2000u) { g_cdc_stalled = true; g_cdc_timeouts++; return false; }
  }
  return true;
}

static uint32_t eeprom_crc_byte(uint32_t crc, uint8_t value) {
  crc ^= value;
  for (unsigned bit = 0; bit < 8; bit++)
    crc = (crc >> 1) ^ ((crc & 1u) ? 0xedb88320u : 0u);
  return crc;
}

static void eeprom_dump_readonly(void) {
  static const char hex[] = "0123456789abcdef";
  char line[160]; uint8_t data[EEPROM_CHUNK]; uint32_t crc = 0xffffffffu;
  int n = snprintf(line, sizeof line, "EEPROM_BEGIN 53 0000 10000 0040\r\n");
  if (!eeprom_cdc_send(line, (uint32_t)n)) return;
  for (uint32_t address = 0; address < EEPROM_WINDOW; address += EEPROM_CHUNK) {
    uint32_t status = 0;
    if (!eeprom_read64((uint16_t)address, data, &status)) {
      n = snprintf(line, sizeof line, "EEPROM_ERROR %04lx MSR=%08lx\r\n",
                   (unsigned long)address, (unsigned long)status);
      eeprom_cdc_send(line, (uint32_t)n);
      return;
    }
    n = snprintf(line, sizeof line, "EEPROM %04lx ", (unsigned long)address);
    for (unsigned k = 0; k < EEPROM_CHUNK; k++) {
      line[n++] = hex[data[k] >> 4]; line[n++] = hex[data[k] & 15u];
      crc = eeprom_crc_byte(crc, data[k]);
    }
    line[n++] = '\r'; line[n++] = '\n';
    if (!eeprom_cdc_send(line, (uint32_t)n)) return;
  }
  n = snprintf(line, sizeof line, "EEPROM_END 10000 %08lx\r\n",
               (unsigned long)(crc ^ 0xffffffffu));
  eeprom_cdc_send(line, (uint32_t)n);
}
#endif
