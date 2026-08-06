/*
 * SPDX-License-Identifier: Apache-2.0
 * embedded/firmware/linker.ld — Phase 15 J-15.2 minimal STM32H7 layout.
 *
 * STM32H743 / H753 (the reference target) memory map:
 *
 *   FLASH   0x0800_0000 .. 0x081F_FFFF  (2 MB)
 *   ITCMRAM 0x0000_0000 .. 0x0000_FFFF  ( 64 KB)
 *   DTCMRAM 0x2000_0000 .. 0x2001_FFFF  (128 KB)
 *   AXISRAM 0x2400_0000 .. 0x2407_FFFF  (512 KB)  ← we use this
 *
 * The stack grows down from the top of AXISRAM. ``_estack`` is read
 * by ``startup.S`` into the MSP at reset.
 *
 * For J-15.2 the layout is *deliberately minimal* — no separate
 * ITCM section, no MPU regions, no FLASH→SRAM data copy. Adding
 * those is J-15.4's job once the bootloader lands.
 *
 * @req SR-DEP-001
 */

ENTRY(Reset_Handler)

MEMORY
{
    FLASH        (rx)  : ORIGIN = 0x08000000, LENGTH = 1024K
    SRAM         (rwx) : ORIGIN = 0x24000000, LENGTH = 512K
    FLIGHT_GNC_SEC             (rw) : ORIGIN = 0x08120000, LENGTH = 128K
    GAIN_TBL_SEC               (rw) : ORIGIN = 0x08140000, LENGTH = 128K
    BOARD_EVENT_BINDING_SEC    (rw) : ORIGIN = 0x08160000, LENGTH = 128K
}


/* Top of stack — placed at the end of SRAM. */
_estack = ORIGIN(SRAM) + LENGTH(SRAM);

SECTIONS
{
    /* The Cortex-M boot ROM reads the first two words of FLASH for
     * MSP + Reset_Handler — both live in the .isr_vector emitted by
     * startup.S. KEEP() prevents --gc-sections from dropping it.    */
    .isr_vector :
    {
        . = ALIGN(4);
        KEEP(*(.isr_vector))
        . = ALIGN(4);
    } >FLASH

    .text :
    {
        . = ALIGN(4);
        *(.text)
        *(.text*)
        *(.rodata)
        *(.rodata*)
        . = ALIGN(4);
        _etext = .;
    } >FLASH

    /* C++ static constructors / destructors — iterated by
     * __libc_init_array (called from Reset_Handler in main.cpp). */
    .preinit_array :
    {
        PROVIDE_HIDDEN (__preinit_array_start = .);
        KEEP (*(.preinit_array*))
        PROVIDE_HIDDEN (__preinit_array_end = .);
    } >FLASH
    .init_array :
    {
        PROVIDE_HIDDEN (__init_array_start = .);
        KEEP (*(SORT(.init_array.*)))
        KEEP (*(.init_array*))
        PROVIDE_HIDDEN (__init_array_end = .);
    } >FLASH
    .fini_array :
    {
        PROVIDE_HIDDEN (__fini_array_start = .);
        KEEP (*(SORT(.fini_array.*)))
        KEEP (*(.fini_array*))
        PROVIDE_HIDDEN (__fini_array_end = .);
    } >FLASH

    /* FLASH load address of .data — Reset_Handler uses this to copy
     * initialised data from FLASH to SRAM at boot. */
    _sidata = LOADADDR(.data);

    .data :
    {
        . = ALIGN(4);
        _sdata = .;
        *(.data)
        *(.data*)
        . = ALIGN(4);
        _edata = .;
    } >SRAM AT >FLASH

    .bss :
    {
        . = ALIGN(4);
        _sbss = .;
        *(.bss)
        *(.bss*)
        *(COMMON)
        . = ALIGN(4);
        _ebss = .;
    } >SRAM

    /* Heap starts after .bss — newlib _sbrk uses `end` as the base. */
    PROVIDE(end = .);
    PROVIDE(_end = .);

    /* ───────── Per-partition NOLOAD sections ─────────
     * Each non-firmware partition gets a dedicated linker section
     * with stable symbol names. The runtime loaders read
     * `_<name>_section_start` to locate each region. */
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

    /DISCARD/ :
    {
        *(.ARM.exidx*)
        *(.ARM.extab*)
        *(.eh_frame*)
    }
}
