/* Boot selector entry. Placed at sector offset 0x500 (flash 0x60001500).
 * The IVT entry points at this vector table, the same convention as IK's header
 * (entry 0x60002000 = IK's vector table). The reset handler sets its own stack and
 * VTOR from a PC-relative address, so the code bytes are position-independent. */
    .syntax unified
    .cpu cortex-m7
    .thumb
    .section .sel_entry, "ax"
    .global sel_vectors
    .align 2
sel_vectors:
    .word 0x20280000            /* initial SP: top of dedicated OCRAM2 (not FlexRAM) */
    .word sel_reset
    .rept 14
    .word sel_fault             /* NMI, HardFault, MemManage, BusFault, UsageFault, ... */
    .endr

    .thumb_func
    .global sel_reset
sel_reset:
    ldr     r0, =0x20280000
    mov     sp, r0
    adr.w   r0, sel_vectors     /* base of this sector's selector, wherever it runs */
    ldr     r1, =0xE000ED08     /* SCB->VTOR: our fault vectors */
    str     r0, [r1]
    dsb
    isb
    bl      sel_main            /* never returns */
1:  b       1b

    .thumb_func
    .global sel_fault
sel_fault:
    ldr     r0, =0x20280000
    mov     sp, r0
    adr.w   r0, sel_vectors
    bl      sel_on_fault        /* boots ToneX; never returns */
2:  b       2b
    .ltorg
