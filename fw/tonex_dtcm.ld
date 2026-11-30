/* ToneX One probe attempt #2: code/data/stack in DTCM (SDP-writable), USB DMA
   buffers (NonCacheable) in OCRAM (bus-master-accessible). Loadable blob is
   DTCM-only; the OCRAM region is NOLOAD (runtime-initialized by the USB stack). */
ENTRY(Reset_Handler)
HEAP_SIZE  = DEFINED(__heap_size__)  ? __heap_size__  : 0x1000;
/* The EVK make rules request 2 KiB. The optional NAM diagnostic's main frame
   alone uses ~1.9 KiB before nested USB/audio/math calls: enforce >=4 KiB. */
STACK_SIZE = MAX(DEFINED(__stack_size__) ? __stack_size__ : 0x1000, 0x1000);

MEMORY
{
  m_core   (RWX) : ORIGIN = 0x20000000, LENGTH = 0x00020000  /* DTCM 128 KB */
  m_ncache (RW)  : ORIGIN = 0x20200000, LENGTH = 0x00040000  /* OCRAM 256 KB (USB DMA) */
  /* Present only with IK's FlexRAM bank map (GPR17=0xFFFFAAAA: 256 KB DTCM + 256 KB ITCM),
     which survives into our RAM image. NOLOAD and never initialized by startup: code using
     these must verify the bank map at runtime first (see dsp_transport.h). */
  m_dtcm_hi (RW) : ORIGIN = 0x20020000, LENGTH = 0x00020000  /* upper 128 KB DTCM */
  m_itcm   (RW)  : ORIGIN = 0x00000100, LENGTH = 0x0003FF00  /* ITCM data use, first 256 B kept free */
}

SECTIONS
{
  .interrupts : { . = ALIGN(4); __VECTOR_TABLE = .; __Vectors = .; KEEP(*(.isr_vector)) . = ALIGN(4); } > m_core
  .text : { . = ALIGN(4); *(.text) *(.text*) *(.rodata) *(.rodata*) *(CodeQuickAccess) *(.glue_7) *(.glue_7t) *(.eh_frame) KEEP(*(.init)) KEEP(*(.fini))
           __a2hot_start = .; KEEP(*(.a2hot)) __a2hot_end = .;  /* empty unless an A2 image: copied to ITCM at runtime */
           . = ALIGN(4); } > m_core
  .ARM.extab : { *(.ARM.extab* .gnu.linkonce.armextab.*) } > m_core
  .ARM : { __exidx_start = .; *(.ARM.exidx*) __exidx_end = .; } > m_core
  .ctors : { __CTOR_LIST__ = .; KEEP(*crtbegin.o(.ctors)) KEEP(*crtbegin?.o(.ctors)) KEEP(*(EXCLUDE_FILE(*crtend?.o *crtend.o) .ctors)) KEEP(*(SORT(.ctors.*))) KEEP(*(.ctors)) __CTOR_END__ = .; } > m_core
  .dtors : { __DTOR_LIST__ = .; KEEP(*crtbegin.o(.dtors)) KEEP(*crtbegin?.o(.dtors)) KEEP(*(EXCLUDE_FILE(*crtend?.o *crtend.o) .dtors)) KEEP(*(SORT(.dtors.*))) KEEP(*(.dtors)) __DTOR_END__ = .; } > m_core
  .preinit_array : { PROVIDE_HIDDEN(__preinit_array_start = .); KEEP(*(.preinit_array*)) PROVIDE_HIDDEN(__preinit_array_end = .); } > m_core
  .init_array : { PROVIDE_HIDDEN(__init_array_start = .); KEEP(*(SORT(.init_array.*))) KEEP(*(.init_array*)) PROVIDE_HIDDEN(__init_array_end = .); } > m_core
  .fini_array : { PROVIDE_HIDDEN(__fini_array_start = .); KEEP(*(SORT(.fini_array.*))) KEEP(*(.fini_array*)) PROVIDE_HIDDEN(__fini_array_end = .); } > m_core

  . = ALIGN(4); __etext = .; __DATA_ROM = .;
  __VECTOR_RAM = __VECTOR_TABLE; __RAM_VECTOR_TABLE_SIZE_BYTES = 0x0;

  .data : { . = ALIGN(4); __DATA_RAM = .; __data_start__ = .; *(.data) *(.data*) *(DataQuickAccess) KEEP(*(.jcr*)) . = ALIGN(4); __data_end__ = .; } > m_core
  __NDATA_ROM = .;

  /* USB DMA buffers: OCRAM, not loaded (zeroed/initialized by the stack at runtime). */
  __NCACHE_REGION_START = ORIGIN(m_ncache);
  .ncache (NOLOAD) :
  {
    __noncachedata_start__ = .;
    *(NonCacheable.init)
    *(NonCacheable)
    . = ALIGN(4);
    __noncachedata_end__ = .;
  } > m_ncache
  __NCACHE_REGION_SIZE = __noncachedata_end__ - __NCACHE_REGION_START;
  __noncachedata_init_end__ = __noncachedata_start__;

  .dtcm_hi (NOLOAD) : { . = ALIGN(8); *(.dtcm_hi .dtcm_hi.*) } > m_dtcm_hi
  .itcm_bss (NOLOAD) : { . = ALIGN(8); *(.itcm_bss .itcm_bss.*) } > m_itcm

  .bss : { . = ALIGN(4); __START_BSS = .; __bss_start__ = .; *(.bss) *(.bss*) *(COMMON) . = ALIGN(4); __bss_end__ = .; __END_BSS = .; } > m_core
  .heap : { . = ALIGN(8); __end__ = .; PROVIDE(end = .); __HeapBase = .; . += HEAP_SIZE; __HeapLimit = .; __heap_limit = .; } > m_core
  .stack : { . = ALIGN(8); . += STACK_SIZE; } > m_core

  __StackTop = ORIGIN(m_core) + LENGTH(m_core);
  __StackLimit = __StackTop - STACK_SIZE;
  PROVIDE(__stack = __StackTop);
  ASSERT(__StackLimit >= __HeapLimit, "region m_core overflowed with stack and heap")
}
