/* ToneX One probe: single-region OCRAM image, loaded via SDP and run from RAM.
   Everything (vectors, code, data, USB DMA buffers, stack, heap) lives in OCRAM
   at 0x20200000 so the USB controller (a bus master that cannot reach TCM) can
   access the DMA structures. Run with D-cache OFF for coherency. */
ENTRY(Reset_Handler)
HEAP_SIZE  = DEFINED(__heap_size__)  ? __heap_size__  : 0x2000;
STACK_SIZE = DEFINED(__stack_size__) ? __stack_size__ : 0x2000;

MEMORY
{
  m_core (RWX) : ORIGIN = 0x20200000, LENGTH = 0x000C0000  /* OCRAM, 768 KB */
}

SECTIONS
{
  __NCACHE_REGION_START = ORIGIN(m_core);
  __NCACHE_REGION_SIZE  = 0;

  .interrupts : { . = ALIGN(4); __VECTOR_TABLE = .; __Vectors = .; KEEP(*(.isr_vector)) . = ALIGN(4); } > m_core
  .text :
  {
    . = ALIGN(4);
    *(.text) *(.text*) *(.rodata) *(.rodata*) *(CodeQuickAccess)
    *(.glue_7) *(.glue_7t) *(.eh_frame)
    KEEP(*(.init)) KEEP(*(.fini))
    . = ALIGN(4);
  } > m_core
  .ARM.extab : { *(.ARM.extab* .gnu.linkonce.armextab.*) } > m_core
  .ARM : { __exidx_start = .; *(.ARM.exidx*) __exidx_end = .; } > m_core
  .ctors : { __CTOR_LIST__ = .; KEEP(*crtbegin.o(.ctors)) KEEP(*crtbegin?.o(.ctors)) KEEP(*(EXCLUDE_FILE(*crtend?.o *crtend.o) .ctors)) KEEP(*(SORT(.ctors.*))) KEEP(*(.ctors)) __CTOR_END__ = .; } > m_core
  .dtors : { __DTOR_LIST__ = .; KEEP(*crtbegin.o(.dtors)) KEEP(*crtbegin?.o(.dtors)) KEEP(*(EXCLUDE_FILE(*crtend?.o *crtend.o) .dtors)) KEEP(*(SORT(.dtors.*))) KEEP(*(.dtors)) __DTOR_END__ = .; } > m_core
  .preinit_array : { PROVIDE_HIDDEN(__preinit_array_start = .); KEEP(*(.preinit_array*)) PROVIDE_HIDDEN(__preinit_array_end = .); } > m_core
  .init_array : { PROVIDE_HIDDEN(__init_array_start = .); KEEP(*(SORT(.init_array.*))) KEEP(*(.init_array*)) PROVIDE_HIDDEN(__init_array_end = .); } > m_core
  .fini_array : { PROVIDE_HIDDEN(__fini_array_start = .); KEEP(*(SORT(.fini_array.*))) KEEP(*(.fini_array*)) PROVIDE_HIDDEN(__fini_array_end = .); } > m_core

  . = ALIGN(4);
  __etext = .; __DATA_ROM = .;
  __VECTOR_RAM = __VECTOR_TABLE;
  __RAM_VECTOR_TABLE_SIZE_BYTES = 0x0;

  /* LMA == VMA (single RAM region): startup's copy is an identity no-op. */
  .data : { . = ALIGN(4); __DATA_RAM = .; __data_start__ = .; *(.data) *(.data*) *(DataQuickAccess) KEEP(*(.jcr*)) . = ALIGN(4); __data_end__ = .; } > m_core
  __NDATA_ROM = .;
  .ncache.init : { __noncachedata_start__ = .; *(NonCacheable.init) . = ALIGN(4); __noncachedata_init_end__ = .; } > m_core
  .ncache : { *(NonCacheable) . = ALIGN(4); __noncachedata_end__ = .; } > m_core
  __DATA_END = .;

  .bss : { . = ALIGN(4); __START_BSS = .; __bss_start__ = .; *(.bss) *(.bss*) *(COMMON) . = ALIGN(4); __bss_end__ = .; __END_BSS = .; } > m_core

  .heap : { . = ALIGN(8); __end__ = .; PROVIDE(end = .); __HeapBase = .; . += HEAP_SIZE; __HeapLimit = .; __heap_limit = .; } > m_core
  .stack : { . = ALIGN(8); . += STACK_SIZE; } > m_core

  __StackTop = ORIGIN(m_core) + LENGTH(m_core);
  __StackLimit = __StackTop - STACK_SIZE;
  PROVIDE(__stack = __StackTop);
  ASSERT(__StackLimit >= __HeapLimit, "region m_core overflowed with stack and heap")
}
