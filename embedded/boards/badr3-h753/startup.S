/*
 * SPDX-License-Identifier: Apache-2.0
 * embedded/boards/badr3-h753/startup.S — Reset path + vector table.
 * @req SR-BRD-BADR3-H753-001, SR-BOOT-001
 *
 * Cortex-M7F entry on the Badr3 H753 (STM32H753IIKx). JIHAD-authored.
 *
 * Boot path on badr3 (DIFFERS from the PX4 H7 boards — no vendor
 * bootloader):
 *   1. The STM32 boot ROM jumps to the application vector table at the
 *      FLASH base 0x08000000 (BOOT pins strapped for FLASH boot).
 *   2. system_stm32h7xx-equivalent startup sets SCB->VTOR = 0x08000000
 *      (the linker places .isr_vector there); the app owns ALL 2 MB of
 *      FLASH. Dev flashing is over the SWD debug port (ST-LINK) — there
 *      is NO app-managed bootloader region (board.yaml bootloader.kind =
 *      jtag-only, flash_method = stlink-swd).
 *   3. THIS file's Reset_Handler runs:
 *        - Re-set SP defensively.
 *        - Copy .data from FLASH (LMA) to AXI_SRAM (VMA).
 *        - Zero .bss.
 *        - Run __libc_init_array (C++ static constructors).
 *        - Call main().
 *
 * The Cortex-M7F init sequence is silicon-mandated and identical to the
 * micoair-h743 / pixhawk-6x Reset_Handler; only the boot context (FLASH
 * base vs a bootloader offset) differs.
 */

    .syntax unified
    .cpu cortex-m7
    .fpu fpv5-d16
    .thumb

    .global g_pfnVectors
    .global Default_Handler

    /* Symbols defined by linker.ld */
    .word _sidata
    .word _sdata
    .word _edata
    .word _sbss
    .word _ebss

/* ─────────────────────────────────────────────────────────────────────
 * Reset_Handler — CPU entry point (vector 1 of the table at 0x08000000).
 * ─────────────────────────────────────────────────────────────────────
 */
    .section  .text.Reset_Handler
    .weak     Reset_Handler
    .type     Reset_Handler, %function
Reset_Handler:
    /* Re-load stack pointer (defensive). */
    ldr   sp, =_estack

    /* ----- Copy .data (LMA in FLASH → VMA in AXI_SRAM) ----- */
    ldr   r0, =_sdata          /* dst (AXI_SRAM) */
    ldr   r1, =_edata
    ldr   r2, =_sidata         /* src (FLASH) */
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

    /* ----- Zero .bss ----- */
    ldr   r2, =_sbss
    ldr   r4, =_ebss
    movs  r3, #0
    b     FillZeroInit

FillZeroLoop:
    str   r3, [r2], #4

FillZeroInit:
    cmp   r2, r4
    bcc   FillZeroLoop

    /* ----- Run C++ static constructors ----- */
    bl    __libc_init_array

    /* ----- Jump to main() ----- */
    bl    main

    /* If main() ever returns (forbidden in flight code), park here. */
ApplicationExit:
    b     ApplicationExit

    .size Reset_Handler, .-Reset_Handler

/* ─────────────────────────────────────────────────────────────────────
 * Default_Handler — fault park. Production firmware overrides
 * HardFault/MemManage/BusFault/UsageFault with the fault-dump recorder
 * (board_init binds Stm32H7FaultDumpDriver via flight_boot).
 * ─────────────────────────────────────────────────────────────────────
 */
    .section  .text.Default_Handler,"ax",%progbits
Default_Handler:
Infinite_Loop:
    b     Infinite_Loop
    .size Default_Handler, .-Default_Handler

/* ─────────────────────────────────────────────────────────────────────
 * Vector table — placed at the start of FLASH (0x08000000) by linker.ld.
 *
 * Baseline: only Cortex-M core exceptions wired. External IRQ vectors are
 * appended as their drivers land (SPI1..5, I2C1/2, FDCAN1/2, USART×8,
 * EXTI DRDY, DMA) — same staged approach as micoair-h743.
 * ─────────────────────────────────────────────────────────────────────
 */
    .section  .isr_vector,"a",%progbits
    .type     g_pfnVectors, %object
    .size     g_pfnVectors, .-g_pfnVectors

g_pfnVectors:
    .word     _estack
    .word     Reset_Handler
    .word     NMI_Handler
    .word     HardFault_Handler
    .word     MemManage_Handler
    .word     BusFault_Handler
    .word     UsageFault_Handler
    .word     0
    .word     0
    .word     0
    .word     0
    .word     SVC_Handler
    .word     DebugMon_Handler
    .word     0
    .word     PendSV_Handler
    .word     SysTick_Handler

    .weak NMI_Handler
    .thumb_set NMI_Handler, Default_Handler
    .weak HardFault_Handler
    .thumb_set HardFault_Handler, Default_Handler
    .weak MemManage_Handler
    .thumb_set MemManage_Handler, Default_Handler
    .weak BusFault_Handler
    .thumb_set BusFault_Handler, Default_Handler
    .weak UsageFault_Handler
    .thumb_set UsageFault_Handler, Default_Handler
    .weak SVC_Handler
    .thumb_set SVC_Handler, Default_Handler
    .weak DebugMon_Handler
    .thumb_set DebugMon_Handler, Default_Handler
    .weak PendSV_Handler
    .thumb_set PendSV_Handler, Default_Handler
    .weak SysTick_Handler
    .thumb_set SysTick_Handler, Default_Handler
