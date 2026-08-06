/*
 * SPDX-License-Identifier: Apache-2.0
 * CATEGORY: flight_optional
 * @req SR-BRD-MPILOT-H753-001 SR-BOOT-001
 *
 * Minimal Cortex-M7 reset path for direct-SWD mPilot images at
 * 0x08000000. Peripheral IRQ vectors are weakly parked until the
 * corresponding production driver supplies a handler.
 */

    .syntax unified
    .cpu cortex-m7
    .fpu fpv5-d16
    .thumb

    .global g_pfnVectors
    .global Default_Handler
    .global mpilot_memory_bootstrap

    .equ MPILOT_RCC_AHB2ENR,       0x580244DC
    .equ MPILOT_D2_SRAM_CLOCKS,    0xE0000000
    .equ MPILOT_SCB_VTOR,          0xE000ED08
    .equ MPILOT_FLASH_VECTOR_BASE, 0x08000000

    /*
     * D2 SRAM1/2/3 clocks are gated after reset on STM32H753. The preflight
     * mailbox lives in SRAM3, so this must run before C/C++ can invalidate or
     * publish the mailbox. The donor firmware enables the same three clocks
     * before using its D2 SRAM storage.
     *
     * Pin VTOR to this direct-SWD image at the same boundary. Otherwise a
     * stale boot layout can route faults/IRQs through foreign vector bytes.
     */
    .section .text.mpilot_memory_bootstrap,"ax",%progbits
    .type mpilot_memory_bootstrap, %function
mpilot_memory_bootstrap:
    ldr r0, =MPILOT_RCC_AHB2ENR
    ldr r1, [r0]
    ldr r2, =MPILOT_D2_SRAM_CLOCKS
    orrs r1, r1, r2
    str r1, [r0]
    ldr r1, [r0]
    ands r1, r1, r2
    cmp r1, r2
    bne MemoryBootstrapFailure
    dsb

    ldr r0, =MPILOT_SCB_VTOR
    ldr r1, =MPILOT_FLASH_VECTOR_BASE
    str r1, [r0]
    dsb
    isb
    ldr r2, [r0]
    cmp r2, r1
    bne MemoryBootstrapFailure
    bx lr

MemoryBootstrapFailure:
    bkpt 0x04
    b MemoryBootstrapFailure
    .size mpilot_memory_bootstrap, .-mpilot_memory_bootstrap

    .section .text.Reset_Handler
    .weak Reset_Handler
    .type Reset_Handler, %function
Reset_Handler:
    ldr sp, =_estack
    bl mpilot_memory_bootstrap

    ldr r0, =_sdata
    ldr r1, =_edata
    ldr r2, =_sidata
CopyData:
    cmp r0, r1
    bcs ZeroBssStart
    ldr r3, [r2], #4
    str r3, [r0], #4
    b CopyData

ZeroBssStart:
    ldr r0, =_sbss
    ldr r1, =_ebss
    movs r2, #0
ZeroBss:
    cmp r0, r1
    bcs RunConstructors
    str r2, [r0], #4
    b ZeroBss

RunConstructors:
    bl __libc_init_array
    bl main

ApplicationExit:
    b ApplicationExit
    .size Reset_Handler, .-Reset_Handler

    .section .text.Default_Handler,"ax",%progbits
Default_Handler:
    b Default_Handler
    .size Default_Handler, .-Default_Handler

    .section .isr_vector,"a",%progbits
    .type g_pfnVectors, %object
g_pfnVectors:
    .word _estack
    .word Reset_Handler
    .word NMI_Handler
    .word HardFault_Handler
    .word MemManage_Handler
    .word BusFault_Handler
    .word UsageFault_Handler
    .word 0
    .word 0
    .word 0
    .word 0
    .word SVC_Handler
    .word DebugMon_Handler
    .word 0
    .word PendSV_Handler
    .word SysTick_Handler
    .size g_pfnVectors, .-g_pfnVectors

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
