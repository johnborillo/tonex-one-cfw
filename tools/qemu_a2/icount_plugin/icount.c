/* Per-TB execution counts: at exit prints "pc ninsns execs" for every TB start pc.
 * Attribution to functions is done afterwards with the ELF symbol table. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "qemu-plugin.h"
QEMU_PLUGIN_EXPORT int qemu_plugin_version = QEMU_PLUGIN_VERSION;
typedef struct { uint64_t pc, execs; uint32_t n; } ent;
#define CAP (1u << 20)
static ent *tab;
static ent *slot(uint64_t pc, uint32_t n) {
  uint64_t h = (pc * 0x9E3779B97F4A7C15ull) >> 44;
  for (;;) { ent *e = &tab[h & (CAP - 1)]; if (!e->pc || (e->pc == pc && e->n == n)) { e->pc = pc; e->n = n; return e; } h++; }
}
static void exec_cb(unsigned int vcpu, void *ud) { (void)vcpu; ((ent *)ud)->execs++; }
static void tb_trans(qemu_plugin_id_t id, struct qemu_plugin_tb *tb) {
  (void)id;
  ent *e = slot(qemu_plugin_tb_vaddr(tb), (uint32_t)qemu_plugin_tb_n_insns(tb));
  qemu_plugin_register_vcpu_tb_exec_cb(tb, exec_cb, QEMU_PLUGIN_CB_NO_REGS, e);
}
static void at_exit(qemu_plugin_id_t id, void *p) {
  (void)id; (void)p;
  const char *out = getenv("ICOUNT_OUT");
  FILE *f = out ? fopen(out, "w") : stderr;
  for (unsigned i = 0; i < CAP; i++) if (tab[i].pc && tab[i].execs) fprintf(f, "%llx %u %llu\n", (unsigned long long)tab[i].pc, tab[i].n, (unsigned long long)tab[i].execs);
  if (out) fclose(f);
}
QEMU_PLUGIN_EXPORT int qemu_plugin_install(qemu_plugin_id_t id, const qemu_info_t *info, int argc, char **argv) {
  (void)info; (void)argc; (void)argv;
  tab = calloc(CAP, sizeof *tab);
  qemu_plugin_register_vcpu_tb_trans_cb(id, tb_trans);
  qemu_plugin_register_atexit_cb(id, at_exit, NULL);
  return 0;
}
