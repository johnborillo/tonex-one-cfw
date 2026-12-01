# icount: per-TB instruction counts for QEMU (TCG plugin)

Used by `tools/qemu_a2/run.py --plugin icount.so` to count the instructions the A2 kernel
executes per block on QEMU's Cortex-M7. QEMU's `qemu-plugin.h` is GPL-licensed, so it is not
kept here; fetch the one matching your QEMU and build:

```bash
v=$(qemu-system-arm --version | sed -n 's/.*version \([0-9.]*\).*/\1/p')
curl -sfLo qemu-plugin.h https://raw.githubusercontent.com/qemu/qemu/v$v/include/plugins/qemu-plugin.h
cc -O2 -shared -fPIC -I stub -I . icount.c -o icount.so
```

`stub/glib.h` stands in for glib (the plugin API only passes GArray/GByteArray pointers), so no
glib development package is needed. Instruction counts are a proxy for time: the pedal measures
real cycles (`deskkit/kernel_lab.py`).
