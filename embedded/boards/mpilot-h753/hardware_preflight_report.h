// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-HW-MPILOT-PREFLIGHT-001
//
// Stable C ABI consumed directly from the target's
// `.mpilot_preflight_report` section over SWD. All measurements are fixed
// point so the wire image is independent of host floating-point formatting.

#pragma once

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {
  MPILOT_PREFLIGHT_REPORT_MAGIC = 0x4D504652U, /* "MPFR" */
  MPILOT_PREFLIGHT_REPORT_SCHEMA_VERSION = 2U,
  MPILOT_PREFLIGHT_REPORT_COMPLETE = 0x444F4E45U, /* "DONE" */
  MPILOT_PREFLIGHT_DEVICE_COUNT = 8U,
  MPILOT_PREFLIGHT_CONFIGURATION_ID_BYTES = 97U,
  MPILOT_PREFLIGHT_DIGEST_BYTES = 65U,
  MPILOT_PREFLIGHT_INSTANCE_ID_BYTES = 97U,
  /* Stable packed-wire offsets consumed by the SWD decoder. */
  MPILOT_PREFLIGHT_REPORT_CRC_OFFSET = 1540U,
  MPILOT_PREFLIGHT_REPORT_COMPLETION_OFFSET = 1544U,
  MPILOT_PREFLIGHT_REPORT_SIZE = 1548U,
};

typedef enum MpilotPreflightOverallStatus {
  MPILOT_PREFLIGHT_NOT_RUN = 0U,
  MPILOT_PREFLIGHT_PASSED = 1U,
  MPILOT_PREFLIGHT_CONFIGURATION_REJECTED = 2U,
  MPILOT_PREFLIGHT_ASSIGNMENT_REJECTED = 3U,
  MPILOT_PREFLIGHT_TRANSPORT_UNAVAILABLE = 4U,
  MPILOT_PREFLIGHT_INITIALIZATION_FAILED = 5U,
  MPILOT_PREFLIGHT_SAMPLE_READ_FAILED = 6U,
  MPILOT_PREFLIGHT_SAMPLE_INVALID = 7U,
  MPILOT_PREFLIGHT_TRANSPORT_CLOSE_FAILED = 8U,
  MPILOT_PREFLIGHT_MEMORY_SELF_TEST_FAILED = 9U,
  MPILOT_PREFLIGHT_PERIPHERAL_BRINGUP_FAILED = 10U,
} MpilotPreflightOverallStatus;

typedef enum MpilotPreflightDeviceId {
  MPILOT_PREFLIGHT_DEVICE_LINS688BF = 1U,
  MPILOT_PREFLIGHT_DEVICE_IIM42652 = 2U,
  MPILOT_PREFLIGHT_DEVICE_ICM45686 = 3U,
  MPILOT_PREFLIGHT_DEVICE_BMM150 = 4U,
  MPILOT_PREFLIGHT_DEVICE_BMP388 = 5U,
  MPILOT_PREFLIGHT_DEVICE_INA228_PM1 = 6U,
  MPILOT_PREFLIGHT_DEVICE_INA228_PM2 = 7U,
  MPILOT_PREFLIGHT_DEVICE_FM25V05 = 8U,
} MpilotPreflightDeviceId;

typedef enum MpilotPreflightDeviceStage {
  MPILOT_PREFLIGHT_DEVICE_NOT_SELECTED = 0U,
  MPILOT_PREFLIGHT_DEVICE_TRANSPORT_UNAVAILABLE = 1U,
  MPILOT_PREFLIGHT_DEVICE_INITIALIZATION_FAILED = 2U,
  MPILOT_PREFLIGHT_DEVICE_SAMPLE_READ_FAILED = 3U,
  MPILOT_PREFLIGHT_DEVICE_SAMPLE_INVALID = 4U,
  MPILOT_PREFLIGHT_DEVICE_SAMPLE_READY = 5U,
  MPILOT_PREFLIGHT_DEVICE_TRANSPORT_CLOSE_FAILED = 6U,
} MpilotPreflightDeviceStage;

typedef enum MpilotPreflightIdentityKind {
  MPILOT_PREFLIGHT_IDENTITY_PRODUCT_ID = 1U,
  MPILOT_PREFLIGHT_IDENTITY_WHO_AM_I = 2U,
  MPILOT_PREFLIGHT_IDENTITY_CHIP_ID = 3U,
  MPILOT_PREFLIGHT_IDENTITY_DEVICE_ID = 4U,
  MPILOT_PREFLIGHT_IDENTITY_FUNCTIONAL_PROBE = 5U,
} MpilotPreflightIdentityKind;

typedef enum MpilotPreflightIdentitySource {
  MPILOT_PREFLIGHT_IDENTITY_NOT_OBSERVED = 0U,
  MPILOT_PREFLIGHT_IDENTITY_OBSERVED_VALUE = 1U,
  MPILOT_PREFLIGHT_IDENTITY_DRIVER_MATCHED_EXPECTED = 2U,
  MPILOT_PREFLIGHT_IDENTITY_DRIVER_PHYSICAL_PROBE = 3U,
} MpilotPreflightIdentitySource;

typedef enum MpilotPreflightMemoryStatus {
  MPILOT_PREFLIGHT_MEMORY_NOT_RUN = 0U,
  MPILOT_PREFLIGHT_MEMORY_PASSED = 1U,
  MPILOT_PREFLIGHT_MEMORY_FAILED = 2U,
} MpilotPreflightMemoryStatus;

typedef enum MpilotPreflightPeripheralStatus {
  MPILOT_PREFLIGHT_PERIPHERAL_OK = 0U,
  MPILOT_PREFLIGHT_PERIPHERAL_INVALID_ACCESSORS = 1U,
  MPILOT_PREFLIGHT_PERIPHERAL_MMIO_UNAVAILABLE = 2U,
  MPILOT_PREFLIGHT_PERIPHERAL_RCC_AHB4_READBACK_FAILED = 3U,
  MPILOT_PREFLIGHT_PERIPHERAL_RCC_APB1L_READBACK_FAILED = 4U,
  MPILOT_PREFLIGHT_PERIPHERAL_RCC_APB2_READBACK_FAILED = 5U,
  MPILOT_PREFLIGHT_PERIPHERAL_RCC_APB4_READBACK_FAILED = 6U,
  MPILOT_PREFLIGHT_PERIPHERAL_INVALID_PIN_CONFIGURATION = 7U,
  MPILOT_PREFLIGHT_PERIPHERAL_GPIO_OUTPUT_TYPE_READBACK_FAILED = 8U,
  MPILOT_PREFLIGHT_PERIPHERAL_GPIO_SPEED_READBACK_FAILED = 9U,
  MPILOT_PREFLIGHT_PERIPHERAL_GPIO_PULL_READBACK_FAILED = 10U,
  MPILOT_PREFLIGHT_PERIPHERAL_GPIO_AF_READBACK_FAILED = 11U,
  MPILOT_PREFLIGHT_PERIPHERAL_GPIO_MODE_READBACK_FAILED = 12U,
} MpilotPreflightPeripheralStatus;

#pragma pack(push, 1)

typedef struct MpilotPreflightDeviceReport {
  uint8_t device_id;
  uint8_t stage;
  uint8_t identity_kind;
  uint8_t identity_source;
  uint8_t selected;
  uint8_t physical_probe_attempted;
  uint8_t identity_verified;
  uint8_t reserved0;
  uint8_t init_status;
  uint8_t sample_status;
  uint8_t close_status;
  uint8_t reserved1;
  uint16_t expected_identity;
  uint16_t observed_identity;
  uint32_t sample_count;
  uint64_t timestamp_us;
  int32_t gyro_millirad_s[3];
  int32_t accel_millimeter_s2[3];
  int32_t temperature_millicelsius;
  char component_instance_id[MPILOT_PREFLIGHT_INSTANCE_ID_BYTES];
} MpilotPreflightDeviceReport;

typedef struct MpilotHardwarePreflightReport {
  uint32_t magic;
  uint16_t schema_version;
  uint16_t report_size;
  uint8_t overall_status;
  uint8_t configuration_validation_code;
  uint8_t configuration_validation_table;
  uint8_t peripheral_bringup_status;
  uint32_t configuration_validation_index;
  uint32_t configuration_version;
  uint8_t required_device_count;
  uint8_t attempted_device_count;
  uint8_t sampled_device_count;
  uint8_t memory_self_test_status;
  char configuration_id[MPILOT_PREFLIGHT_CONFIGURATION_ID_BYTES];
  char configuration_sha256[MPILOT_PREFLIGHT_DIGEST_BYTES];
  char catalog_snapshot_sha256[MPILOT_PREFLIGHT_DIGEST_BYTES];
  char topology_fingerprint[MPILOT_PREFLIGHT_DIGEST_BYTES];
  MpilotPreflightDeviceReport devices[MPILOT_PREFLIGHT_DEVICE_COUNT];
  uint32_t crc32;
  uint32_t completion_marker;
} MpilotHardwarePreflightReport;

#pragma pack(pop)

/*
 * This symbol is zero until the target executes the preflight. A collector
 * must reject it unless magic/schema/size, CRC, and completion_marker all
 * validate. completion_marker means "report committed", not "test passed".
 */
extern volatile MpilotHardwarePreflightReport
    g_mpilot_hardware_preflight_report;

#ifdef __cplusplus
} /* extern "C" */
#endif
