# Pixhawk 6X catalog source register — 2026-08-02

## Scope and authority

This record captures manufacturer and upstream-BSP facts used by the m13
hardware catalog.  It is `catalog_only` evidence under Rule #95.  It does not
claim that an m13 Pixhawk 6X has been electrically probed, booted, or HIL
tested.

Manufacturer values are retained with their published meaning.  A typical
current is recorded as `current_typ_a`; it is not relabelled as a maximum.
Likewise, a radio transmit peak is recorded as `current_peak_a`.  Any future
design margin must be a separately versioned project policy and must not alter
the source value.

## Board identity and sensor-set variants

- Holybro Pixhawk 6X technical specification:
  <https://docs.holybro.com/autopilot/pixhawk-6x/technical-specification>
- PX4 FMUv6X board source used for the immutable SPI/UART mapping:
  <https://github.com/PX4/PX4-Autopilot/tree/43cccdea0e57cf92a58562d2d7a1cba0854395f7/boards/px4/fmu-v6x>
- PX4 `spi.cpp` at the inspected commit:
  <https://github.com/PX4/PX4-Autopilot/blob/43cccdea0e57cf92a58562d2d7a1cba0854395f7/boards/px4/fmu-v6x/src/spi.cpp>
- PX4 serial-port mapping:
  <https://docs.px4.io/v1.16/en/flight_controller/pixhawk6x.html#serial-port-mapping>

The PX4 source defines seven distinct sensor sets.  Of direct relevance:

| PX4 sensor set | SPI1 | SPI2 | SPI3 |
| --- | --- | --- | --- |
| `V6X_0` | ICM-20649 | ICM-42688-P | BMI088 gyro + accelerometer |
| `V6X_3` | ICM-42670-P | ICM-42688-P | BMI088 gyro + accelerometer |
| `V6X_6` | ICM-45686 | IIM-42652 | ADIS16470 |
| `V6X_8` | ICM-45686 or IIM-42653 | ICM-45686 or IIM-42653 | ICM-45686 or IIM-42653 |

Therefore the former m13 tuple “ICM-45686 + ICM-42688-P + BMI088” did not
describe any published Pixhawk 6X sensor set.  It must never be treated as a
physical board configuration.  The exact sensor-set revision must be selected
before producing flight authority.

The SPI topology is interpreted together with the pinned
`init/rc.board_sensors` startup script. The topology defines legal chip-select
device types; the startup script defines actual probe order, fallbacks,
per-revision barometer selection, and the V6X_1 RM3100 exception. Both inputs
are required to reconstruct the runtime hardware tuple.

The common ADC ladder uses ordinal 7 as `HW_ID_EEPROM`. For `V6X_16`, PX4
reads the extended FMU-module revision from the `MTD_MFT_REV` partition of the
I2C4 24LC64T EEPROM at address `0x50` (`boards/px4/fmu-v6x/src/mtd.cpp`). The
SPI5 FM25V02A stores parameters and is not the source of this revision value.

The serial mapping is USART1/GPS1 (`/dev/ttyS0`) and UART7/TELEM1
(`/dev/ttyS6`).  GPS and telemetry connector logic is 3.3 V while the
peripheral supply is 5 V.  POWER1/POWER2 are external SMBus power-module
ports; INA226/BQ40Z80 parts are not inferred as on-board components.

## Component facts

### Bosch BMI088

- Datasheet: <https://www.bosch-sensortec.com/media/boschsensortec/downloads/datasheets/bst-bmi088-ds001.pdf>
- Document: `BST-BMI088-DS000-19`, revision 1.9, January 2024.
- Retrieved PDF SHA-256:
  `53ab734dba49ac202fa6182fc2b545df6c6d7459c9fec6e851a1209e6bac417e`.
- At 3.0 V and 25 °C the published normal-mode typical currents are
  150 µA for the accelerometer and 5 mA for the gyroscope at 1 kHz;
  combined typical current is 5.15 mA.  The table does not publish a combined
  guaranteed maximum.

### TDK ICM-42688-P

- Product and official datasheet link:
  <https://www.invensense.tdk.com/en-us/products/consumer/icm-42688-p/>
- Datasheet: <https://invensense.tdk.com/wp-content/uploads/2020/04/ds-000347_icm-42688-p-datasheet.pdf>
- Document: `DS-000347`.
- Published Low-Noise six-axis current: 0.88 mA.  It is retained as a
  typical operating value, not a guaranteed maximum.

### TDK ICM-45686

- Product and official datasheet link:
  <https://www.invensense.tdk.com/en-us/products/6-axis/icm-45686/>
- Datasheet: <https://invensense.tdk.com/wp-content/uploads/documentation/DS-000577_ICM-45686.pdf>
- Document: `DS-000577`.
- Published Low-Noise six-axis current at 1600 Hz: 0.42 mA.  It is retained
  as a typical operating value, not a guaranteed maximum.

### TDK ICP-20100

- Product page: <https://www.invensense.tdk.com/en-us/products/smartpressure/icp-20100/>
- Datasheet: <https://invensense.tdk.com/wp-content/uploads/2022/08/DS-000416-ICP-20100-v1.4.pdf>
- Getting-started application note:
  <https://invensense.tdk.com/wp-content/uploads/2021/09/AN-000270-Getting-Started-with-ICP-20100_v1.0.pdf>
- Documents: `DS-000416` revision 1.4 and `AN-000270` revision 1.0.
- The datasheet defines I2C address `0x63` for AD0=0 and `0x64` for AD0=1.
  The pinned PX4 `rc.board_sensors` source binds the internal V6X sensor to
  I2C4 address `0x64`; this is a board-integration fact, not a universal chip
  default.
- MODE1 is documented at 120 Hz ODR and 222 uA typical.  It is retained as
  `current_typ_a`, not promoted to a maximum.  A signed power budget therefore
  still needs an authored worst-case current or measured rail evidence.

### Bosch BMM150

- Datasheet:
  <https://www.bosch-sensortec.com/media/boschsensortec/downloads/datasheets/bst-bmm150-ds001.pdf>
- Document: `BST-BMM150-DS001-05`, revision 1.4, April 2020.
- The I2C address is `0x10` when SDO is tied low, matching the pinned PX4
  V6X startup source.  The regular 10 Hz preset draws 0.5 mA typical.
- Bosch separately publishes maximum active measurement-phase currents of
  20 mA on VDD and 270 uA on VDDIO.  Their conservative sum is retained as
  `current_peak_a = 0.02027`; it is not mislabeled as an average current.

### Holybro H-RTK F9P rover module

- Holybro specification:
  <https://docs.holybro.com/gps-and-rtk-system/zed-f9p-h-rtk-series/specification>
- Holybro pinout:
  <https://docs.holybro.com/gps-and-rtk-system/f9p-h-rtk-series/standard-f9p-uart/pinout>
- u-blox ZED-F9P-05B datasheet:
  <https://content.u-blox.com/sites/default/files/documents/ZED-F9P-05B_DataSheet_UBXDOC-963802114-12824.pdf>
- u-blox integration manual:
  <https://content.u-blox.com/sites/default/files/ZED-F9P_IntegrationManual_UBX-18010802.pdf>
- ZED-F9P datasheet SHA-256:
  `a84b30d1968fb6f6342fe14532085d9dc0105b3b20949065212388bc82902503`.
- Module supply: 4.75–5.25 V; UART logic: 3.3 V; published module current:
  approximately 250 mA; default UART: 115200 baud at 5 Hz.  The approximately
  250 mA value is not a published maximum.

The u-blox bare receiver and the Holybro powered module are deliberately not
electrically conflated.  Bare-chip 3 V consumption cannot be used as the load
of a 5 V module containing antenna, filtering, compass, and regulation.

### RFDesign RFD900x

- Datasheet: <https://files.rfdesign.com.au/Files/documents/RFD900x%20DataSheet%20V1.2.pdf>
- Document revision 1.2; PDF SHA-256:
  `988483feeb5b8d45e9fe1190da223ad9f7843cc67d31016f07392a8ba3e31609`.
- Supply: 5 V nominal; UART I/O: 3.3 V; serial baud range:
  2400–1,000,000; maximum-power transmit peak: 1 A at 30 dBm; receive
  current: 60 mA typical; mass: 14 g; dimensions: 30 × 57.7 × 12.8 mm.

### Texas Instruments INA226

- Product page: <https://www.ti.com/product/INA226>
- Datasheet: <https://www.ti.com/lit/ds/symlink/ina226.pdf>
- Datasheet revision B; PDF SHA-256:
  `99885a0f3a52c837376c6e86411b9ea623dea9f0cf278c06cddb68d5b31b3137`.
- Supply: 2.7–5.5 V; quiescent supply current: 330 µA typical,
  420 µA maximum.  The 420 µA value is the chip's own supply load; it is not
  the tens-of-amperes current measured through an external shunt.
- For the retired low-voltage Holybro PM02D, Holybro identifies INA226 and
  I2C address 0x41.  PX4/Holybro use a 500 µΩ shunt for this module family:
  <https://docs.holybro.com/power-module-and-pdb/power-module/digital-power-module-pm-setup>.

### Texas Instruments INA228

- Product page: <https://www.ti.com/product/INA228>
- Datasheet: <https://www.ti.com/lit/ds/symlink/ina228.pdf>
- Datasheet revision A; PDF SHA-256:
  `a138d39eeee04f8388426fed204c2f4012e75d36e95b60b0751ef003cd277447`.
- Supply: 2.7–5.5 V; quiescent supply current: 640 µA typical,
  1.1 mA maximum.  The 1.1 mA value is the monitor IC's own supply load;
  it is not the current measured through the external shunt.
- The m13 INA228 integration retains the driver's explicit A0=A1=GND
  address `0x40`.  That address is an installation fact and remains a
  separately authored assignment field rather than part of the Pixhawk
  I2C connector identity.

### Texas Instruments BQ40Z80

- Product page: <https://www.ti.com/product/BQ40Z80>
- Datasheet: <https://www.ti.com/lit/ds/symlink/bq40z80.pdf>
- Technical reference manual: <https://www.ti.com/lit/ug/sluubt5c/sluubt5c.pdf>
- Datasheet SHA-256:
  `50ed07b8e1af9580c4661392d370c111a658c673ade06be756fbc953007bae45`.
- TRM SHA-256:
  `91f8d882b1b9779d5efd08a87f778d080266340a8f7fa785a89bbffa98acde53`.
- Published NORMAL-mode supply current: 663 µA typical.  The datasheet does
  not publish a guaranteed NORMAL-mode maximum.  BQ40Z80 is an external
  battery-pack component and is not inferred merely because Pixhawk exposes
  SMBus pins.

## Remaining physical evidence

Before promotion above `catalog_only`, capture the actual Pixhawk 6X hardware
revision, external GPS SKU, radio SKU, power-module SKU/address, successful
driver probes, bus traces, measured rail current, and HIL results below
`docs/validation/pixhawk-6x/`.  No entry in this source register substitutes
for those observations.
