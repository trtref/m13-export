/*
 * SPDX-License-Identifier: Apache-2.0
 * embedded/boards/badr3-h753/linker.ld — Memory map for Badr3 H753 rev 1.1.
 * @req SR-BRD-006, SR-BRD-013
 *
 * STM32H753II layout on the custom Badr3 PCB. Memory addresses are silicon
 * facts (RM0433 §2.3), transcribed (read-only) from the operator's
 * STM32CubeIDE linker:
 *   ../../../../753RS/753RS/OC753RS-Badr3All_v1.1/STM32H753IIKX_FLASH.ld
 *
 * Unlike pixhawk-6x / micoair-h743 (PX4 bootloader at 0x08000000, app at
 * 0x08020000), Badr3 is a custom board flashed directly over SWD (ST-Link).
 * There is NO vendor bootloader region — the application owns all 2 MB of
 * FLASH from 0x08000000.
 *
 * AXI_SRAM is 512 KB on H753 (vs 288 KB on the H743 used by micoair).
 *
 * Stack lives at the top of DTCM. Heap is intentionally empty for the
 * flight target — JIHAD enforces no dynamic allocation in flight code
 * (Rule #26).
 *
 * Status: authored from the native linker; HIL link verification is a
 * follow-up alongside startup.S (PENDING_PLAN.md J-R2.1-BADR3).
 */

ENTRY(Reset_Handler)

MEMORY
{
    /* Application FLASH — authority-separated package layout (R7-005).
     *
     *   sectors 0-7    bank 1: FIRMWARE              (1024K, build key)
     *   sector  1      bank 2: FLIGHT_GNC            (128K, GNC authority)
     *   sector  3      bank 2: BOARD_EVENT_BINDING  (128K, event release authority)
     *   sector  2      bank 2: RESERVED              (128K)
     *   sector  7      bank 2: CAL                   (128K, calibration key — Axiom 3b)
     *
     * Same bank-2 layout as pixhawk-6x / micoair-h743 — same package symbols.
     * The only difference is the firmware partition grows from 896 K
     * → 1024 K because no PX4 bootloader region is reserved.
     */
    FLASH        (rx)  : ORIGIN = 0x08000000, LENGTH = 1024K   /* sectors 0-7 bank 1 */
    FLIGHT_GNC_SEC             (rw) : ORIGIN = 0x08120000, LENGTH = 128K
    GAIN_TBL_SEC               (rw) : ORIGIN = 0x08140000, LENGTH = 128K
    BOARD_EVENT_BINDING_SEC    (rw) : ORIGIN = 0x08160000, LENGTH = 128K
    CAL_SECTION  (rw)  : ORIGIN = 0x081E0000, LENGTH = 128K    /* sector 7 bank 2 (Axiom 3b) */

    /* Tightly-coupled instruction RAM (Cortex-M7 CPU-only, 0-WS). */
    ITCM_RAM    (rwx) : ORIGIN = 0x00000000, LENGTH = 64K

    /* Tightly-coupled data RAM (128 KB contiguous). STACK at the top. */
    DTCM_RAM    (rwx) : ORIGIN = 0x20000000, LENGTH = 128K

    /* AXI SRAM (D1 domain) — main RAM. 512 KB on H753. */
    AXI_SRAM    (rwx) : ORIGIN = 0x24000000, LENGTH = 512K

    /* AHB SRAM (D2 domain) — DMA buffer staging. */
    SRAM1       (rwx) : ORIGIN = 0x30000000, LENGTH = 128K
    SRAM2       (rwx) : ORIGIN = 0x30020000, LENGTH = 128K
    SRAM3       (rwx) : ORIGIN = 0x30040000, LENGTH = 32K

    /* AHB SRAM (D3 domain) — BDMA target. */
    SRAM4       (rwx) : ORIGIN = 0x38000000, LENGTH = 64K

    /* Backup SRAM (survives reset; flight-phase checkpoint storage). */
    BKPRAM      (rwx) : ORIGIN = 0x38800000, LENGTH = 4K
}


/* Stack top at end of DTCM. */
_estack       = ORIGIN(DTCM_RAM) + LENGTH(DTCM_RAM);
_stack_size   = 16K;

SECTIONS
{
    /* ───────── Vector table (must be first in FLASH) ─────────
     * The Cortex-M7 reads SP from offset 0 and Reset_Handler from offset 4
     * at 0x08000000 on reset.
     */
    .isr_vector :
    {
        . = ALIGN(4);
        KEEP(*(.isr_vector))
        . = ALIGN(4);
    } > FLASH

    /* ───────── Code + read-only data ───────── */
    .text :
    {
        . = ALIGN(4);
        *(.text)
        *(.text*)
        *(.rodata)
        *(.rodata*)
        *(.glue_7)
        *(.glue_7t)
        *(.eh_frame)
        KEEP (*(.init))
        KEEP (*(.fini))
        . = ALIGN(4);
        _etext = .;
    } > FLASH

    /* ARM unwind tables. */
    .ARM.extab   : { *(.ARM.extab* .gnu.linkonce.armextab.*) } > FLASH
    .ARM         :
    {
        __exidx_start = .;
        *(.ARM.exidx*)
        __exidx_end = .;
    } > FLASH

    /* ───────── C++ static constructors / destructors ───────── */
    .preinit_array :
    {
        PROVIDE_HIDDEN (__preinit_array_start = .);
        KEEP (*(.preinit_array*))
        PROVIDE_HIDDEN (__preinit_array_end = .);
    } > FLASH
    .init_array :
    {
        PROVIDE_HIDDEN (__init_array_start = .);
        KEEP (*(SORT(.init_array.*)))
        KEEP (*(.init_array*))
        PROVIDE_HIDDEN (__init_array_end = .);
    } > FLASH
    .fini_array :
    {
        PROVIDE_HIDDEN (__fini_array_start = .);
        KEEP (*(SORT(.fini_array.*)))
        KEEP (*(.fini_array*))
        PROVIDE_HIDDEN (__fini_array_end = .);
    } > FLASH

    /* ───────── .data (FLASH source → AXI_SRAM at boot) ───────── */
    _sidata = LOADADDR(.data);
    .data :
    {
        . = ALIGN(4);
        _sdata = .;
        *(.data)
        *(.data*)
        . = ALIGN(4);
        _edata = .;
        . = ALIGN(16);
        FILL(0xffff)
        . += 16;
    } > AXI_SRAM AT> FLASH

    /* ───────── .bss (zeroed by Reset_Handler) ───────── */
    .bss :
    {
        . = ALIGN(4);
        _sbss = .;
        __bss_start__ = _sbss;
        *(.bss)
        *(.bss*)
        *(COMMON)
        . = ALIGN(4);
        _ebss = .;
        __bss_end__ = _ebss;
    } > AXI_SRAM

    /* ───────── DMA buffer pool in SRAM1 (cache-line aligned) ───────── */
    .dma_buffers (NOLOAD) :
    {
        . = ALIGN(32);
        KEEP(*(.dma_buffers))
        . = ALIGN(32);
    } > SRAM1

    /* ───────── BDMA buffer pool in SRAM4 (D3 domain) ───────── */
    .bdma_buffers (NOLOAD) :
    {
        . = ALIGN(32);
        KEEP(*(.bdma_buffers))
        . = ALIGN(32);
    } > SRAM4

    /* ───────── Backup RAM (flight-phase checkpoint) ───────── */
    .backup_ram (NOLOAD) :
    {
        . = ALIGN(4);
        KEEP(*(.backup_ram))
        . = ALIGN(4);
    } > BKPRAM

    /* ───────── End-of-image marker (heap floor; UNUSED in flight) ───── */
    ._user_heap_stack :
    {
        . = ALIGN(8);
        PROVIDE ( end = . );
        PROVIDE ( _end = . );
        . = ALIGN(8);
    } > AXI_SRAM

    /* ───────── Per-partition NOLOAD sections (Phase 3a J-BPI.3a.2) ─────────
     * Each non-firmware partition gets a dedicated linker section with stable
     * symbol names. Same layout as pixhawk-6x + micoair-h743 (sectors 0-7
     * bank 2 → authority-separated package sections + CAL). */
    .flight_gnc_section (NOLOAD) :
    {
        . = ALIGN(4);
        _flight_gnc_section_start = .;
        . = . + LENGTH(FLIGHT_GNC_SEC);
        _flight_gnc_section_end = .;
        . = ALIGN(4);
    } > FLIGHT_GNC_SEC
    _flight_gnc_section_size = LENGTH(FLIGHT_GNC_SEC);

    .gain_table_section (NOLOAD) :
    {
        . = ALIGN(4);
        _gain_table_section_start = .;
        . = . + LENGTH(GAIN_TBL_SEC);
        _gain_table_section_end = .;
        . = ALIGN(4);
    } > GAIN_TBL_SEC
    _gain_table_section_size = LENGTH(GAIN_TBL_SEC);

    .board_event_binding_section (NOLOAD) :
    {
        . = ALIGN(4);
        _board_event_binding_section_start = .;
        . = . + LENGTH(BOARD_EVENT_BINDING_SEC);
        _board_event_binding_section_end = .;
        . = ALIGN(4);
    } > BOARD_EVENT_BINDING_SEC
    _board_event_binding_section_size = LENGTH(BOARD_EVENT_BINDING_SEC);

    /* ───────── CAL section (Phase 4 J-CAL.K1, retained) ─────────
     * Sector 7 bank 2. Same convention as pixhawk-6x — Axiom 3b:
     * writable post-flash with the calibration key. */
    .cal_section (NOLOAD) :
    {
        . = ALIGN(4);
        _cal_section_start = .;
        . = . + LENGTH(CAL_SECTION);
        _cal_section_end = .;
        . = ALIGN(4);
    } > CAL_SECTION
    _cal_section_size = LENGTH(CAL_SECTION);

    /DISCARD/ :
    {
        libc.a   ( * )
        libm.a   ( * )
        libgcc.a ( * )
    }

    .ARM.attributes 0 : { *(.ARM.attributes) }
}
