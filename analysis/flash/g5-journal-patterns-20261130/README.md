# G5 journal byte-pattern investigation (offline only)

Examined 21 saved 4096-byte views of flash offset `0x140000`, including the G5 preflight full dump, install before/after full dumps, seven immediate rechecks, six timing-configuration reads, and five cold IK-option-word fresh-loader reads. No device or SSH commands were issued for this analysis. See `metrics.json` for carrier and sector SHA256 hashes, exact input paths, per-64-byte bit densities and successive comparison counts.

## Direct observations

All sector views have three regions: a contiguous all-zero prefix, a roughly 200-byte region transitioning from sparse ones to dense ones, and a contiguous all-FF suffix. This is a boundary-shaped pattern rather than recognizable records, text, headers or checksums. No journal-format parser has been established, so calling the region a journal does not establish its encoding or intended contents.

| Saved group | Views | All-zero prefix length | All-FF suffix begins | Variable positions within group |
| --- | ---: | --- | --- | --- |
| Preflight | 1 | `0x441` | `0x528` | n/a |
| Install before/after | 2 | `0x441` | `0x528` | 24, `0x49b..0x520` |
| Immediate recheck | 7 | `0x441` or `0x44e` | `0x528` | 64, `0x441..0x525` |
| Existing-config timing | 3 | `0x44e`, `0x463`, `0x44e` | `0x528` | 34, `0x44e..0x512` |
| 30 MHz read-config | 3 | `0x440`, `0x441`, `0x441` | `0x528` | 21, `0x440..0x525` |
| Cold IK-fresh | 5 | `0x53d`, then `0x531` | `0x5fc` | 47, `0x531..0x5fb` |

Offsets in this table are relative to the sector. Add `0x140000` for flash offsets. All 21 views differ only at 351 byte positions, bounded by sector offsets `0x440..0x5fb`. Both all-zero and all-FF plateaus outside that interval are stable across this entire evidence set.

Within each multiread group, every adjacent pair changes bits in **both directions**. The install before→after difference is 24 bytes, 16 zero→one bits and 10 one→zero bits. Recheck prefix length itself retreats and advances (`0x441, 0x441, 0x44e, 0x44e, 0x44e, 0x441, 0x44e`). Therefore no simple monotonically advancing program-to-zero process explains the short-term variations by itself. Similarly a simple erase-to-one process cannot explain both directions.

The transition moves significantly later between the warm reads and the cold-fresh group: the last warm read→first cold read has 339 differing bytes, **1,658 one→zero bits and zero zero→one bits**. In fact, every cold view's set one-bits is a subset of every warm view's set one-bits. This does establish a directional change in returned data between those evidence groups. It does not establish physical flash programming: the groups also differ in power/controller state, setup and history. Within the cold group the remaining boundary bits again fluctuate in both directions.

Known boot-sector and padded NAM-slot reads in the timing and cold-test evidence remained byte-exact. Both 4096-byte and 256-byte command chunk sizes reproduced local variability in the immediate recheck; a USB packet-boundary corruption explanation would need to account for the localization to fixed flash offsets and stable control regions.

## Candidate explanations and limits

1. **Marginal read behavior near partially programmed cells or another data-dependent boundary.** The localized bit-level flicker, stable zero/FF plateaus, and altered returned boundary after a configuration/power transition fit this class. Nothing in these saved byte arrays establishes cell health, voltage, temperature, actual program history or read disturb.
2. **Systematic read-path or controller interpretation problem.** Addressing, FlexSPI setup, cache/AHB versus IP-command behavior, and encryption/remapping state remain candidates until independent raw reads agree. Stable control regions make a generic all-address failure less likely; they do not eliminate a region-specific issue.
3. **An actual progressive zeroing event between groups plus marginal reads within groups.** The later directional boundary is compatible with this two-part explanation. A source/command audit and independent read evidence are needed before attributing it to IK, the RAM loader, an interrupt, or flash hardware. No saved read proves who or what caused it.
4. **Generic random host/USB transport corruption** is a weaker fit because all variability is confined to these boundary addresses while much larger controls match. There is no evidence of a global byte slip or broad random corruption. Transport remains unexcluded without end-to-end checks or an independent path.

Neither the lesser variable-byte count at 30 MHz nor the two different prefix ranges proves a clock-based fix. There are only three reads in each timing phase, the phase order differs, and neither phase is stable.

## Discriminating next tests (proposal only; not executed)

- Audit the exact saved flashloader command path, read-memory implementation and controller configuration before device work. Determine whether reads use a flash API or ordinary XIP memcpy, and whether any setup issues write-enable, status-register write, erase, program, reset or ongoing operation commands. Confirm actual address windows and controller IDs.
- On the next explicitly scoped read-only device test, compare the same small boundary windows through **independent read paths** (e.g. direct SPI/IP read versus AHB memory read), with unchanged timing and no erase/program commands. Read stable zero, transition, FF and known-structured code controls in the same sequence. Agreement/disagreement should be recorded byte-for-byte and with raw transaction evidence.
- Read the same flash positions with different requested start addresses and lengths (shifted relative to USB and read-buffer boundaries). Errors following flash addresses support a data/address-specific path; errors following stream positions support framing/buffering. Avoid treating either result alone as physical-cell proof.
- If controller state can be inspected without modifying flash, record flash status/busy state and controller registers, including cache/AHB configuration and any encryption range. A busy device or mismatched mapping would materially change the interpretation.
- Preserve every snapshot; never restore or rewrite this IK sector from a fluctuating read. No evidence here justifies waiving G5 verification or accepting a majority-voted journal image as the true bytes.
