# MicoAir H743 catalog-source record

Date: 2026-08-02  
Physical-validation level: `catalog_only`

This record supports catalog and BSP tuple authoring only. It is not bench,
HIL, environmental, or flight evidence.

## Board population and buses

The MicoAir H743 facts used by the BSP were checked against the current PX4
board definition:

- `default.px4board`: compiled devices and serial-port configuration.
- `init/rc.board_sensors`: boot-started on-board sensors.
- `src/spi.cpp`: BMI270 on SPI2/PA15 and BMI088 gyro/accelerometer on
  SPI2/PD5/PD4.
- `src/i2c.cpp`: I2C1 external and I2C2 internal.
- `src/timer_config.cpp`: the first four TIM1 PWM channels.
- `nuttx-config/include/board.h`: USART, FDCAN, timer, and clock pin routing.

Authoritative upstream root:
`https://github.com/PX4/PX4-Autopilot/tree/main/boards/micoair/h743`.

## BMI270 electrical input

Bosch Sensortec document `BST-BMI270-DS000-07` specifies 685 microampere
typical current for accelerometer + gyroscope normal mode at maximum ODR,
1.8 V, and 25 C. The catalog records this as `current_typ_a: 0.000685`; it is
not promoted to a worst-case value.

Source:
`https://www.bosch-sensortec.com/media/boschsensortec/downloads/datasheets/bst-bmi270-ds000.pdf`.

## DPS310 electrical input and board address

Infineon document `Infineon-DPS310-DataSheet-v01_02-EN` specifies a
345-microampere typical pressure-measurement peak at 1.8 V and 25 C. The
catalog therefore records `current_typ_a: 0.000345`, explicitly as a typical
operating value rather than a worst-case limit. The same document defines
`0x77` as the device default and `0x76` when SDO is pulled low; the published
MicoAir board sensor start command selects `0x76`, so the board-effective
catalog address is `0x76`.

Source:
`https://www.infineon.com/assets/row/public/documents/24/49/infineon-dps310-datasheet-en.pdf`.

## IST8310 electrical input and board address

iSentek's active-product page specifies 1.72--3.6 V operation and 320
microamperes at 50 Hz. The catalog records `current_typ_a: 0.000320` with the
50 Hz operating point preserved; it is not represented as a maximum. The
published MicoAir I2C sensor command and the runtime driver's configured tuple
both use the fixed `0x0E` address.

Source:
`https://www.isentek.com/news.php/products/oo-MMAw5N5`.

## Remaining physical gap

No MicoAir H743 unit was connected during this work. Oscilloscope/logic-analyzer
captures, sensor identity reads, UART/CAN loopback, PWM measurements, power-rail
tests, and HIL remain required before raising the physical-validation level.
