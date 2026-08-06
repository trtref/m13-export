/*
 * SPDX-License-Identifier: Apache-2.0
 * embedded/boards/pixhawk-6x/linker.ld — Memory map for Pixhawk 6X (FMUv6X) rev A.
 * @req SR-BRD-006, SR-BRD-013
 *
 * STM32H753II layout on the Pixhawk 6X PCB (RM0433 §2.3 silicon spec).
 * The first 128 KB of FLASH (0x08000000..0x0801FFFF) is reserved for the
 * vendor-shipped PX4 bootloader (px_uploader.py-compatible).  Application
 * code starts at 0x08020000 and may use the next 1920 KB.  The trailing
 * 128 KB of bank 2 (0x081E0000..0x081FFFFF) holds extras (parameter
 * storage, etc.).
 *
 * Memory layout transcribed from PX4 datasheet:
 *   /home/yoga/PX4-Autopilot/boards/px4/fmu-v6x/nuttx-config/scripts/script.ld
 * (read-only reference per docs/system/PX4_LEVERAGE.md v2 §2.1.  No PX4
 *  source code copied; only memory addresses, which are facts about the
 *  STM32H753II silicon imposed by ST.)
 *
 * Provenance row: docs/system/PROVENANCE.md §3 row dated 2026-05-10.
 *
 * Stack lives in DTCM1 (PX4 convention; fastest interrupt entry).  Heap
 * is intentionally empty for the flight target — JIHAD enforces no
 * dynamic allocation in flight code (R5.10 property tests + Phase 6
 * design rule).  Host/dev tools may still link with sbrk; this script
 * targets the cross-build only.
 */

ENTRY(Reset_Handler)

MEMORY
{
    /* PX4 bootloader region (vendor-managed; do NOT overlap on flight
       builds — px_uploader.py refuses to flash binaries that overlap.) */
    PX4_BOOTLDR (rx)  : ORIGIN = 0x08000000, LENGTH = 128K

    /* JIHAD application FLASH region (transcribed from PX4 script.ld
       MEMORY{FLASH (rx)} line).
     *
     * Authority-separated package layout (R7-005):
     *
     *   sector 0       bank 1: PX4 bootloader        (128K, vendor)
     *   sectors 1-7    bank 1: FIRMWARE              (896K, build key)
     *   sector  1      bank 2: FLIGHT_GNC            (128K, GNC release authority)
     *   sector  2      bank 2: RESERVED              (128K)
     *   sector  3      bank 2: BOARD_EVENT_BINDING  (128K, event release authority)
     *   sector  7      bank 2: CAL                   (128K, calibration key — Axiom 3b)
     *
     * STM32H753II flash erase granularity is 128 KB (RM0433 §4.3.4) —
     * every independently writable package occupies one full sector.
     * Package sections are NOLOAD and written through their separate
     * FlightRelease/GCS/calibration authorities.
     *
     * @req SR-DEP-001 SR-BRD-006 SR-BOOT-001 */
    FLASH        (rx)  : ORIGIN = 0x08020000, LENGTH = 896K    /* sectors 1-7 bank 1 */
    FLIGHT_GNC_SEC             (rw) : ORIGIN = 0x08120000, LENGTH = 128K
    GAIN_TBL_SEC               (rw) : ORIGIN = 0x08140000, LENGTH = 128K
    BOARD_EVENT_BINDING_SEC    (rw) : ORIGIN = 0x08160000, LENGTH = 128K
    CAL_SECTION  (rw)  : ORIGIN = 0x081E0000, LENGTH = 128K    /* sector 7 bank 2 (Axiom 3b) */

    /* Tightly-coupled instruction RAM (Cortex-M7 CPU-only, 0-WS).
       JIHAD reserves it for ISR vectors that benefit from 0-latency
       fetch (none mapped here yet; left available for R2.6 critical
       ISRs). */
    ITCM_RAM    (rwx) : ORIGIN = 0x00000000, LENGTH = 64K

    /* Tightly-coupled data RAM — 64 KB blocks, dual ports.  STACK
       lives at the top of DTCM1 (matches PX4 NuttX convention). */
    DTCM1_RAM   (rwx) : ORIGIN = 0x20000000, LENGTH = 64K
    DTCM2_RAM   (rwx) : ORIGIN = 0x20010000, LENGTH = 64K

    /* AXI SRAM (D1 domain) — main RAM for .data / .bss / heap-equivalents. */
    AXI_SRAM    (rwx) : ORIGIN = 0x24000000, LENGTH = 512K

    /* AHB SRAM (D2 domain) — DMA buffer staging (cache-line aligned). */
    SRAM1       (rwx) : ORIGIN = 0x30000000, LENGTH = 128K
    SRAM2       (rwx) : ORIGIN = 0x30020000, LENGTH = 128K
    SRAM3       (rwx) : ORIGIN = 0x30040000, LENGTH = 32K

    /* AHB SRAM (D3 domain) — BDMA target (lowest-power domain). */
    SRAM4       (rwx) : ORIGIN = 0x38000000, LENGTH = 64K

    /* Backup SRAM (survives reset; flight-phase checkpoint storage). */
    BKPRAM      (rwx) : ORIGIN = 0x38800000, LENGTH = 4K
}


/* Stack top at end of DTCM1 (matches PX4 NuttX convention).
   STACK_SIZE is consumed by .stack section below; the reserve is just
   a sanity floor that linker checks won't overrun other sections. */
_estack       = ORIGIN(DTCM1_RAM) + LENGTH(DTCM1_RAM);
_stack_size   = 16K;

SECTIONS
{
    /* ───────── Vector table (must be first in FLASH) ─────────
     * The Cortex-M7 reads SP+entry from address 0x08020000 on reset
     * (assuming SCB->VTOR is set to FLASH origin, which the boot ROM
     *  does by default when BOOT0 is low).  PX4 bootloader hands
     *  control to whatever vector table sits at 0x08020000.
     *
     * The vector table MUST stay first so the PX4 bootloader's
     * `jump_to_app` helper reads SP from offset 0 and Reset_Handler
     * from offset 4 — its contract is fixed by PX4 silicon expectations,
     * see PX4-Autopilot/platforms/nuttx/src/px4/stm/stm32_common/bootloader/.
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

    /* ARM unwind tables (kept even with -fno-exceptions because libgcc
       references __exidx_start/end). */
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

    /* ───────── .data (FLASH source → AXI_SRAM at boot) ─────────
     * Pad the trailing 16 bytes per STM32H7 flash write granularity
     * (256-bit / 32-byte blocks).  PX4's script.ld does the same trick.
     */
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

    /* ───────── DMA buffer pool in SRAM1 (cache-line aligned) ─────────
     * STM32H7 cache line = 32 bytes; DMA peripherals require buffers
     * aligned to 32 bytes to avoid partial-line invalidation issues. */
    .dma_buffers (NOLOAD) :
    {
        . = ALIGN(32);
        KEEP(*(.dma_buffers))
        . = ALIGN(32);
    } > SRAM1

    /* ───────── BDMA buffer pool in SRAM4 (D3 domain) ─────────
     * The basic-DMA controller can ONLY reach SRAM4 in the D3 domain.
     * I2C4 + LPUART traffic uses BDMA, so their buffers live here. */
    .bdma_buffers (NOLOAD) :
    {
        . = ALIGN(32);
        KEEP(*(.bdma_buffers))
        . = ALIGN(32);
    } > SRAM4

    /* ───────── Backup RAM (flight-phase checkpoint) ─────────
     * Survives soft reset (and even brown-out if VBAT is wired).  JIHAD
     * stores the last "known good" flight phase + checksum here so
     * recovery after a watchdog reset can resume the right sequence. */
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
     * Each non-firmware partition gets a dedicated linker section
     * with stable symbol names. The loaders (Phase 3b-3e) read
     * `_<name>_section_start` to locate each region without
     * hard-coding the address. The CAL section (Phase 4 K1) is
     * the existing pattern; the 6 new partitions follow it
     * verbatim. */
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

    /* ───────── CAL section (Phase 4 J-CAL.K1) ─────────
     * Reserved 128 KB sector for the sensor calibration record.
     * NOLOAD so the firmware bin file does NOT contain CAL bytes —
     * the section is written separately by the calibration tool
     * (Phase 4 K3) using cal_flash_writer.cpp. Symbols below let
     * calibration_loader.cpp (K2) and cal_flash_writer.cpp (K3)
     * locate the section without hard-coding the address. */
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
