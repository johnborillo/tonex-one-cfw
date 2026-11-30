/* SEL_BASE (address of the vector table, sector offset 0x500) is passed with --defsym. */
ENTRY(sel_reset)
SECTIONS
{
  . = SEL_BASE;
  .text : {
    KEEP(*(.sel_entry))
    *(.text .text.*)
    *(.rodata .rodata.*)
  }
  .data : { *(.data .data.*) }
  .bss  : { *(.bss .bss.* COMMON) }
  /DISCARD/ : { *(.ARM.exidx* .comment) }
  ASSERT(SIZEOF(.text) <= 0xA00, "selector code overlaps the config block")
  ASSERT(SIZEOF(.data) == 0 && SIZEOF(.bss) == 0, "selector must not use RAM variables")
}
