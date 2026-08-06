/*
 * SPDX-License-Identifier: Apache-2.0
 * embedded/firmware/startup.S — Phase 15 J-15.2 minimal vector table.
 *
 * The Cortex-M expects a 16-entry "system vectors" block at the start
 * of FLASH followed by the device-specific IRQ vectors. We only need
 * the first two entries to boot:
 *
 *   * Initial stack pointer  (read into MSP at reset)
 *   * Reset_Handler          (jumped to right after MSP load)
 *
 * Everything else points at Default_Handler so any spurious IRQ ends
 * up at a breakpoint instead of running random code. This is the
 * absolute minimum table that arm-none-eabi-ld will accept — once
 * J-15.4 wires real peripherals we'll fill in NMI / HardFault /
 * SysTick / and the device-specific IRQ slots.
 *
 * @req SR-DEP-001
 */
    .syntax unified
    .cpu cortex-m7
    .fpu fpv5-d16
    .thumb

    .section .isr_vector,"a",%progbits
    .type   g_pfnVectors, %object
    .size   g_pfnVectors, .-g_pfnVectors

g_pfnVectors:
    .word _estack                  /* 0x0000  Initial stack pointer       */
    .word Reset_Handler            /* 0x0004  Reset                       */
    .word Default_Handler          /* 0x0008  NMI                         */
    .word Default_Handler          /* 0x000C  HardFault                   */
    .word Default_Handler          /* 0x0010  MemManage                   */
    .word Default_Handler          /* 0x0014  BusFault                    */
    .word Default_Handler          /* 0x0018  UsageFault                  */
    .word 0                        /* 0x001C  Reserved                    */
    .word 0                        /* 0x0020  Reserved                    */
    .word 0                        /* 0x0024  Reserved                    */
    .word 0                        /* 0x0028  Reserved                    */
    .word Default_Handler          /* 0x002C  SVC                         */
    .word Default_Handler          /* 0x0030  DebugMon                    */
    .word 0                        /* 0x0034  Reserved                    */
    .word Default_Handler          /* 0x0038  PendSV                      */
    .word Default_Handler          /* 0x003C  SysTick                     */

/* ─────────────────────────────────────────────────────────────────────
 * Reset_Handler — CPU entry point. Copies .data from FLASH to RAM,
 * zeros .bss, calls __libc_init_array, then main().
 * ───────────────────────────────────────────────────────────────────── */
    .section .text.Reset_Handler
    .weak   Reset_Handler
    .type   Reset_Handler, %function
Reset_Handler:
    ldr   sp, =_estack

    /* Copy .data (LMA → VMA) */
    ldr   r0, =_sdata
    ldr   r1, =_edata
    ldr   r2, =_sidata
    movs  r3, #0
    b     CopyDataInit

CopyDataLoop:
    ldr   r4, [r2, r3]
    str   r4, [r0, r3]
    adds  r3, r3, #4

CopyDataInit:
    adds  r4, r0, r3
    cmp   r4, r1
    bcc   CopyDataLoop

    /* Zero .bss */
    ldr   r2, =_sbss
    ldr   r4, =_ebss
    movs  r3, #0
    b     FillZeroInit

FillZeroLoop:
    str   r3, [r2], #4

FillZeroInit:
    cmp   r2, r4
    bcc   FillZeroLoop

    /* Call __libc_init_array (C++ constructors) */
    bl    __libc_init_array

    /* Call main() */
    bl    main

    /* If main returns, loop forever */
    b     .

/* ─────────────────────────────────────────────────────────────────────
 * Default_Handler — catch-all for unused interrupts. Loops forever.
 * ───────────────────────────────────────────────────────────────────── */
    .section .text.Default_Handler
    .weak   Default_Handler
    .type   Default_Handler, %function
Default_Handler:
    b     .

    .end
