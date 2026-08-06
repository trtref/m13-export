/**
 * Read-only schema mirror for the board/linker flash-layout evidence endpoint.
 *
 * Phase 0B intentionally exposes no Burn authoring, build, sign, upload, or
 * certificate request wrapper. These interfaces remain because the Python
 * server still owns a GET-only historical/diagnostic response contract and
 * Rule #14 requires its cross-language shape to stay explicit.
 */

export type FlashMethod = "dfu" | "swd" | "can";

export type FlashPartitionRole =
  | "payload"
  | "protected"
  | "reserved"
  | "calibration";

export interface FlashPartitionInfo {
  name: string;
  linker_region: string;
  address: string;
  end_address: string;
  size_bytes: number;
  bank: 1 | 2;
  role: FlashPartitionRole;
  writable_by_upload: boolean;
}

export interface FlashLayoutResponse {
  board_id: string;
  available: boolean;
  source: string | null;
  total_bytes: number;
  firmware_origin: string | null;
  preferred_method: string | null;
  supported_methods: FlashMethod[];
  automatic_rollback: false;
  partitions: FlashPartitionInfo[];
  detail?: string;
}
