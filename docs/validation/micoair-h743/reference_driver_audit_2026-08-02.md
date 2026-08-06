# MicoAir H743 reference-driver applicability audit

Date: 2026-08-02  
Reference: `goz/‏‏GNC_STM - نسخة`  
Target: `embedded/boards/micoair-h743`

This is a compatibility audit, not evidence that donor-board electrical
results transfer to MicoAir. A driver is reusable only after its protocol,
port, voltage, rate, ownership, and board population agree with the target.

## Reused by the system and applicable to MicoAir

| Capability | System implementation | MicoAir endpoint | Verdict |
| --- | --- | --- | --- |
| UBX GPS | `embedded/drivers/gps/ubx` | USART3 / GPS1 | selectable external device |
| NavData160 GPS | `embedded/drivers/gps/navdata160` | USART3 / GPS1 | selectable external device |
| PWM/DShot fins | `embedded/drivers/actuator/pwm_dshot` | TIM1 main outputs | selectable external device |
| XQPower CAN fins | `embedded/drivers/actuator/xqpower_can` | FDCAN1, 500 kbit/s | selectable external device; sole FDCAN1 owner |
| INA226 | `embedded/drivers/power/ina226` | external I2C1, address 0x41 | selectable external device |
| INA228 | `embedded/drivers/power/ina228` | external I2C1, address 0x40 | selectable external device |
| BQ40Z80 | `embedded/drivers/power/bq40z80` | external battery SMBus, address 0x0B | selectable external device |
| RFD900x | `embedded/drivers/radio/rfd900x` | USART1 / TELEM1 | selectable external device |

The reference INA228 code is useful as a register-level implementation
cross-check, but its donor-board tuple is not copied: the donor uses PM
addresses and rails specific to that board. MicoAir keeps the installation
address authored by its connector configuration: INA226 is `0x41`, while the
distinct INA228 runtime is `0x40`.

## Reused by the system but not interchangeable on MicoAir

The reference also contributed or informed system drivers for LINS688BF,
ICM45686, IIM42652, BMM150, BMP388, DroneCAN GPS, AC160 serial servos, CAN
ignition/fuze devices, FRAM, EEPROM, ADC rail monitoring, and SD storage.
Those implementations remain useful to the shared driver library and to
boards whose manifests expose the matching hardware.

They are not offered as substitutions for MicoAir's fixed on-board sensors:

- MicoAir's populated IMUs are BMI270 and BMI088 on SPI2.
- Its populated barometer is DPS310 on internal I2C2.
- Its populated magnetometer is IST8310 on internal I2C2.
- AC160 requires its documented serial physical interface; a bare 3.3 V UART
  declaration is not proof that the required transceiver is installed.
- DroneCAN GPS would share the only FDCAN1 controller with XQPower. It is not
  exposed until bus ownership and the MicoAir boot/runtime binding are
  implemented and tested.
- The donor CAN ignition/fuze hardware and addresses are board-specific and
  cannot stand in for MicoAir's absent on-board pyro circuitry.
- Donor FRAM/EEPROM, ADC channels, and SDMMC pin tuples are not MicoAir pin
  evidence.

## MicoAir-specific authority

The fixed sensor population and buses come from the PX4 MicoAir H743 board
definition, not from the donor project. The BMI270 configuration image is
generated from a pinned Bosch SensorAPI revision and committed so firmware
builds remain network-free and deterministic.

## Remaining boundary

The software now implements the fixed sensor buses and the compatible
external-device paths above. Pitot, external pyro shield, generic raw UART,
board ADC, system tick, and SDMMC remain explicitly pending rather than being
silently satisfied by an electrically different donor implementation.

No MicoAir unit was connected for this audit. SPI identity reads, I2C device
probes, UART/CAN loopback, PWM/DShot waveforms, power measurements, storage,
and HIL remain physical-validation work.
