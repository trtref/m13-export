/*
 * SPDX-License-Identifier: Apache-2.0
 * CATEGORY: flight_optional
 * @req SR-BRD-006 SR-BRD-MPILOT-H753-001
 *
 * STM32H753IIK6 direct-SWD memory map for mPilot RC06. The observed goz
 * image starts at 0x08000000; no unverified PX4 bootloader reservation is
 * made. Bank 2 uses the canonical JIHAD signed-payload partition layout.
 * Link success is structural evidence only; m13 flash/HIL remains pending.
 */

ENTRY(Reset_Handler)

MEMORY
{
    FLASH          (rx)  : ORIGIN = 0x08000000, LENGTH = 1024K
    FLIGHT_GNC_SEC             (rw) : ORIGIN = 0x08120000, LENGTH = 128K
    GAIN_TBL_SEC               (rw) : ORIGIN = 0x08140000, LENGTH = 128K
    BOARD_EVENT_BINDING_SEC    (rw) : ORIGIN = 0x08160000, LENGTH = 128K
    CAL_SECTION    (rw)  : ORIGIN = 0x081E0000, LENGTH = 128K

    ITCM_RAM       (rwx) : ORIGIN = 0x00000000, LENGTH = 64K
    DTCM_RAM       (rwx) : ORIGIN = 0x20000000, LENGTH = 128K
    AXI_SRAM       (rwx) : ORIGIN = 0x24000000, LENGTH = 512K
    SRAM1          (rwx) : ORIGIN = 0x30000000, LENGTH = 128K
    SRAM2          (rwx) : ORIGIN = 0x30020000, LENGTH = 128K
    SRAM3          (rwx) : ORIGIN = 0x30040000, LENGTH = 32K
    SRAM4          (rwx) : ORIGIN = 0x38000000, LENGTH = 64K
    BKPRAM         (rwx) : ORIGIN = 0x38800000, LENGTH = 4K
}


_estack = ORIGIN(DTCM_RAM) + LENGTH(DTCM_RAM);
_stack_size = 16K;

SECTIONS
{
    .isr_vector :
    {
        . = ALIGN(4);
        KEEP(*(.isr_vector))
        . = ALIGN(4);
    } > FLASH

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
        KEEP(*(.init))
        KEEP(*(.fini))
        . = ALIGN(4);
        _etext = .;
    } > FLASH

    .ARM.extab : { *(.ARM.extab* .gnu.linkonce.armextab.*) } > FLASH
    .ARM :
    {
        __exidx_start = .;
        *(.ARM.exidx*)
        __exidx_end = .;
    } > FLASH

    .preinit_array :
    {
        PROVIDE_HIDDEN(__preinit_array_start = .);
        KEEP(*(.preinit_array*))
        PROVIDE_HIDDEN(__preinit_array_end = .);
    } > FLASH
    .init_array :
    {
        PROVIDE_HIDDEN(__init_array_start = .);
        KEEP(*(SORT(.init_array.*)))
        KEEP(*(.init_array*))
        PROVIDE_HIDDEN(__init_array_end = .);
    } > FLASH
    .fini_array :
    {
        PROVIDE_HIDDEN(__fini_array_start = .);
        KEEP(*(SORT(.fini_array.*)))
        KEEP(*(.fini_array*))
        PROVIDE_HIDDEN(__fini_array_end = .);
    } > FLASH

    _sidata = LOADADDR(.data);
    .data :
    {
        . = ALIGN(4);
        _sdata = .;
        *(.data)
        *(.data*)
        . = ALIGN(4);
        _edata = .;
    } > AXI_SRAM AT> FLASH

    .bss (NOLOAD) :
    {
        . = ALIGN(4);
        _sbss = .;
        __bss_start__ = .;
        *(.bss)
        *(.bss*)
        *(COMMON)
        . = ALIGN(4);
        _ebss = .;
        __bss_end__ = .;
    } > AXI_SRAM

    .dma_buffers (NOLOAD) :
    {
        . = ALIGN(32);
        KEEP(*(.dma_buffers))
        . = ALIGN(32);
    } > SRAM1

    .bdma_buffers (NOLOAD) :
    {
        . = ALIGN(32);
        KEEP(*(.bdma_buffers))
        . = ALIGN(32);
    } > SRAM4

    /*
     * Fixed SWD mailbox for the hardware-preflight report. It is NOLOAD so
     * the binary carries no invented evidence; firmware invalidates it at
     * entry and commits DONE only after the physical probe and CRC finish.
     */
    .mpilot_preflight_report (NOLOAD) :
    {
        . = ALIGN(4);
        KEEP(*(.mpilot_preflight_report))
    } > SRAM3

    .mpilot_preflight_sram_test (NOLOAD) :
    {
        . = ALIGN(32);
        KEEP(*(.mpilot_preflight_sram_test))
        . = ALIGN(32);
    } > SRAM3

    .backup_ram (NOLOAD) :
    {
        . = ALIGN(4);
        KEEP(*(.backup_ram))
        . = ALIGN(4);
    } > BKPRAM

    ._user_heap_stack (NOLOAD) :
    {
        . = ALIGN(8);
        PROVIDE(end = .);
        PROVIDE(_end = .);
        . = ALIGN(8);
    } > AXI_SRAM

    .flight_gnc_section (NOLOAD) :
    {
        _flight_gnc_section_start = .;
        . += LENGTH(FLIGHT_GNC_SEC);
        _flight_gnc_section_end = .;
    } > FLIGHT_GNC_SEC
    _flight_gnc_section_size = LENGTH(FLIGHT_GNC_SEC);

    .gain_table_section (NOLOAD) :
    {
        _gain_table_section_start = .;
        . += LENGTH(GAIN_TBL_SEC);
        _gain_table_section_end = .;
    } > GAIN_TBL_SEC
    _gain_table_section_size = LENGTH(GAIN_TBL_SEC);

    .board_event_binding_section (NOLOAD) :
    {
        _board_event_binding_section_start = .;
        . += LENGTH(BOARD_EVENT_BINDING_SEC);
        _board_event_binding_section_end = .;
    } > BOARD_EVENT_BINDING_SEC
    _board_event_binding_section_size = LENGTH(BOARD_EVENT_BINDING_SEC);

    .cal_section (NOLOAD) :
    {
        _cal_section_start = .;
        . += LENGTH(CAL_SECTION);
        _cal_section_end = .;
    } > CAL_SECTION
    _cal_section_size = LENGTH(CAL_SECTION);

    /DISCARD/ : { *(.note.GNU-stack) }
}

ASSERT(_estack <= ORIGIN(DTCM_RAM) + LENGTH(DTCM_RAM),
       "mPilot stack exceeds DTCM")
ASSERT(ADDR(.mpilot_preflight_report) == ORIGIN(SRAM3),
       "mPilot preflight report address drift")
ASSERT(SIZEOF(.mpilot_preflight_report) == 1548,
       "mPilot preflight report ABI size drift")
ASSERT(SIZEOF(.mpilot_preflight_sram_test) == 256,
       "mPilot preflight SRAM scratch size drift")
