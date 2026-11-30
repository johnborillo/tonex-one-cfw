/* Opt-in isolated MCU benchmark. Never routes test vectors to the DAC.
 * Included after the board audio functions in the diagnostic main.c.
 */
#ifndef TONEX_NAM_BENCH_H
#define TONEX_NAM_BENCH_H
#include <string.h>
#include "nam_lstm.h"
#include "nam_fixture.h"

static volatile float g_nam_bench_sink;
extern uint32_t __StackLimit, __StackTop;
static bool g_nam_stack_marked;
static void nam_stack_mark(void) {
  uintptr_t lower = (uintptr_t)&__StackLimit;
  uintptr_t upper = (uintptr_t)__get_MSP() - 128u;
  if (upper <= lower || upper >= (uintptr_t)&__StackTop) return;
  for (uintptr_t p = lower; p < upper; p += sizeof(uint32_t))
    *(volatile uint32_t *)p = 0xa5a55a5au;
  g_nam_stack_marked = true;
}
static uint32_t nam_stack_used(void) {
  if (!g_nam_stack_marked) return 0;
  uintptr_t p = (uintptr_t)&__StackLimit, top = (uintptr_t)&__StackTop;
  while (p < top && *(volatile uint32_t *)p == 0xa5a55a5au) p += sizeof(uint32_t);
  return (uint32_t)(top - p); // conservative: marker leaves 128 bytes below live SP
}
static void nam_benchmark(void) {
  const unsigned frames = 32, blocks = 1024, keep = 256;
  static float captured[256];
  float input[32], output[32]; nam_lstm_state state;
  char line[192]; uint32_t seed = 0x12345678u, maximum = 0;
  uint64_t total = 0; int old_out = g_out, old_tone = g_tone;
  g_out = 0; g_tone = 0; cp_set(AUDIO_OUTPUT_MUTE_CP, 'H');
  audio_wait_ms(5);
  if (!nam_lstm_reset(&nam_fixture_model, &state)) {
    const char error[] = "NAM_ERROR invalid fixture\r\n";
    eeprom_cdc_send(error, sizeof error - 1); goto done;
  }
  MSDK_EnableCpuCycleCounter();
  uint32_t before = DWT->CYCCNT;
  for (volatile unsigned k = 0; k < 100; k++) {}
  if (DWT->CYCCNT == before) {
    const char error[] = "NAM_ERROR no cycle counter\r\n";
    eeprom_cdc_send(error, sizeof error - 1); goto done;
  }
  for (unsigned block = 0; block < blocks; block++) {
    for (unsigned k = 0; k < frames; k++) {
      seed = 1664525u * seed + 1013904223u;
      input[k] = ((int32_t)(seed >> 8) - 0x800000) / 8388608.0f;
    }
    before = DWT->CYCCNT;
    nam_lstm_block(&nam_fixture_model, &state, input, output, frames);
    uint32_t elapsed = DWT->CYCCNT - before;
    total += elapsed; if (elapsed > maximum) maximum = elapsed;
    for (unsigned k = 0; k < frames; k++) {
      if (!isfinite(output[k])) {
        const char error[] = "NAM_ERROR nonfinite output\r\n";
        eeprom_cdc_send(error, sizeof error - 1); goto done;
      }
      g_nam_bench_sink = output[k];
      unsigned index = block * frames + k;
      if (index < keep) captured[index] = output[k];
    }
    tud_task(); // USB responsive; audio ISR continues throughout this benchmark
  }
  int length = snprintf(line, sizeof line,
    "NAM_BENCH hidden=%u weights=%u rate=%u frames=%u blocks=%u cpu_hz=%lu avg_cycles=%lu max_cycles=%lu deadline_cycles=%lu\r\n",
    nam_fixture_model.hidden, (unsigned)nam_fixture_model.weight_count,
    nam_fixture_model.sample_rate, frames, blocks, (unsigned long)SystemCoreClock,
    (unsigned long)(total/blocks), (unsigned long)maximum,
    (unsigned long)((uint64_t)SystemCoreClock*frames/nam_fixture_model.sample_rate));
  if (!eeprom_cdc_send(line, (uint32_t)length)) goto done;
  length = snprintf(line, sizeof line, "NAM_STACK used_bytes=%lu reserved_bytes=%lu\r\n",
                    (unsigned long)nam_stack_used(),
                    (unsigned long)((uintptr_t)&__StackTop - (uintptr_t)&__StackLimit));
  if (!eeprom_cdc_send(line, (uint32_t)length)) goto done;
  length = snprintf(line, sizeof line, "NAM_MODEL sha256=%s revision=%s\r\n", NAM_FIXTURE_SHA256, NAM_FIXTURE_REVISION);
  if (!eeprom_cdc_send(line, (uint32_t)length)) goto done;
  for (unsigned k = 0; k < keep; k++) {
    uint32_t bits; memcpy(&bits, &captured[k], sizeof bits);
    length = snprintf(line, sizeof line, "NAM_OUT %u %08lx\r\n", k, (unsigned long)bits);
    if (!eeprom_cdc_send(line, (uint32_t)length)) goto done;
  }
  {
    const char end[] = "NAM_END 256\r\n";
    eeprom_cdc_send(end, sizeof end - 1);
  }
done:
  if (g_audio_ready) { cp_set(AUDIO_OUTPUT_MUTE_CP, 'L'); g_tone = old_tone; g_out = old_out; }
}
#endif
