/*
 * SPDX-License-Identifier: Apache-2.0
 * embedded/boards/micoair-h743/startup.S — Reset path + vector table.
 * @req SR-BRD-007, SR-BRD-013, SR-BRD-MICOAIR-H743-001
 *
 * Cortex-M7F entry on MicoAir H743 (STM32H743VIT6 in LQFP100). This
 * file is JIHAD-authored. PX4's `boards/micoair/h743/nuttx-config/scripts/
 * script.ld` was consulted as a silicon-layout datasheet for the section
 * ordering convention; no PX4 source code is copied. See
 * docs/system/PX4_LEVERAGE.md v2 §2.1 + PROVENANCE.md §3.
 *
 * Boot path on MicoAir H743 (identical to pixhawk-6x):
 *   1. STM32 boot ROM jumps to PX4 bootloader at 0x08000000 (vendor).
 *   2. PX4 bootloader (px_uploader.py-compatible, board_id=1166)
 *      verifies a CRC over the JIHAD application image, then switches
 *      SCB->VTOR to the JIHAD vector table at 0x08020000 and jumps to
 *      its Reset_Handler.
 *   3. THIS file's Reset_Handler runs:
 *        - Re-set SP defensively.
 *        - Copy .data from FLASH (LMA) to AXI_SRAM (VMA).
 *        - Zero .bss.
 *        - Run __libc_init_array (C++ static constructors).
 *        - Call main().
 *
 * Note: J-R2.2.1 signed-firmware overlay was rescoped out 2026-05-17
 * (fire-and-forget tactical + USB-only flashing). Reset_Handler does
 * NOT invoke a signature verifier; integrity is the PX4 bootloader's
 * CRC check + physical security model. (Same policy as pixhawk-6x.)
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
 * Reset_Handler — CPU entry point.
 * Vector 1 in the table at 0x08020000 points here.
 * (Functionally identical to pixhawk-6x Reset_Handler — only the board
 *  context differs; the Cortex-M7F init sequence is silicon-mandated.)
 * ─────────────────────────────────────────────────────────────────────
 */
    .section  .text.Reset_Handler
    .weak     Reset_Handler
    .type     Reset_Handler, %function
Reset_Handler:
    /* Re-load stack pointer (defensive; see file header note). */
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
 * Default_Handler — fault park.  Production firmware overrides
 * HardFault/MemManage/BusFault/UsageFault with diagnostic recorders
 * (planned R2.6 fdir/fault_handlers.cpp).
 * ─────────────────────────────────────────────────────────────────────
 */
    .section  .text.Default_Handler,"ax",%progbits
Default_Handler:
Infinite_Loop:
    b     Infinite_Loop
    .size Default_Handler, .-Default_Handler

/* ─────────────────────────────────────────────────────────────────────
 * Vector table — placed at the start of FLASH (0x08020000) by linker.ld.
 *
 * R2.1.X-micoair baseline: only Cortex-M core exceptions wired. External
 * IRQ vectors are appended as their drivers land:
 *   - SPI{2}          → R2.3.X-bmi270 + reused R2.3.3 BMI088
 *   - I2C{1,2}        → R2.3.X-dps310 + reused R2.3.7b IST8310 + R2.3.8 MS4525DO
 *   - USART{...}      → R2.6.3 telemetry
 *   - FDCAN{1}        → R2.4.X-fdcan reused
 *   - EXTI{0..15}     → R2.3.x DRDY pins (where present)
 *   - DMA{1,2}        → R2.3.x DMA streams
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

    /* External IRQ slots (STM32H7 vector table extends well past this).
       Each slot is filled with Default_Handler until its driver wires
       in a strong override. R2.3+ fills SPI/I2C/USART/EXTI/DMA. */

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
