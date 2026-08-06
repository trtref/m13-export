# Hardware Configurator / Stage 6 unification baseline

Date: 2026-07-21  
Work item: `J-HW-CONFIG-UNIFY.P0`  
Evidence ceiling: repository inspection and host/SIL execution; no target-HAL or HIL evidence.

## Catalog identity conflict

The pre-cutover system exposed two unrelated identifier families:

| Source | Rows | Identifier examples | Runtime surface |
|---|---:|---|---|
| `data/hw_catalog/{boards,sensors,protocols}.yaml` | 6 boards, 12 sensors, 5 protocols | `px4/fmu-v6x`, `bosch/bmi088`, `mavlink-v2` | legacy `/api/hw/*` |
| `data/components/index.generated.json` | 26 components, including 3 boards and 18 driver-backed rows | `pixhawk-6x`, `imu-bmi088`, `power-monitor-ina228` | legacy `/api/components/*` |
| `embedded/boards/*/board.yaml` + BSP/pin maps | 3 boards | `pixhawk-6x`, `micoair-h743`, `badr3-h753` | build and board runtime |

Direct overlap between the 23 L2 catalog IDs and the 26 generated component IDs was **0**. The cutover is therefore recorded by the **offline-only** `tools/hardware_stage6_legacy_migration.py` report and `2026-07-21-hardware-stage6-legacy-id-migration-fixture.json`; `HardwareCatalogV2` owns only canonical namespaces (`board/`, `component/`, `protocol/`, `driver/`, `endpoint/`) and contains no runtime migration table. Vue code, Pinia state, and runtime services may not contain alias tables.

The legacy board catalog also advertises four boards without an on-disk BSP (`px4/fmu-v6c`, `ark/fmu-v6x`, `px4/fmu-v6x-rt`, and `cuav/x7-plus`). The archival fixture marks all four `retired` with no canonical target rather than pretending they are buildable. Likewise, `ublox/zed-f9p` and `featherweight/pyro-computer` are explicitly `unmappable`: converting a specific GNSS part to a generic UBX driver or inventing a missing pyro implementation would lose identity.

## One-time migration and backup contract

The reviewed cutover fixture covers all **49** pre-cutover source identities: 43 exact mappings, 4 retired boards, and 2 unmappable parts. Its inventory and decision hashes are deterministic. The mapping exists only in the offline tool and archival fixture; it is not imported by the backend or frontend.

The old configurator state was browser/Pinia state, so no server-owned legacy draft database existed to rewrite or back up. For an operator-exported legacy draft, the tool's `--archive-dir ... --legacy-draft ...` mode first creates a byte-exact backup, then writes a non-authoritative envelope listing every translation and every missing HardwareConfigurationV2 field. It refuses payloads carrying signing markers and never modifies the input. With no draft arguments it backs up both complete source trees (`data/hw_catalog` and `data/components`) plus a hash manifest. Default invocation is dry-run and writes nothing.

## API and consumer inventory

| Surface | Production consumers found before cutover | Authority problem |
|---|---|---|
| `/api/hw/*` | standalone configurator API/store/components and hw build cards | independent catalog, validation and build chain |
| `/api/components/*` | Stage 1 review helpers and Stage 6 pages 6.0/6.1/6.2/6.7 | procurement/component list without endpoint identity |
| `/api/hardware/*` | Stage 6 inventory, wiring, calibration, actuator and power probes; calibration coefficient lifetime checks | probe/evidence surface, not an authored configuration service |

The canonical additions are `GET /api/hardware/catalog` and CRUD/validate/topology/evidence/materialize/build/sign under `/api/hardware-configurations`. Legacy probe routes remain measurements only; they cannot author topology or mint readiness authority.

## Probe-body truth baseline

| Probe | Body before cutover | Previous source escalation | Cutover contract |
|---|---|---|---|
| inventory | generated/static host data | bridge process alive → `hardware` | target-device HAL scope required; otherwise 503 or explicit `synthetic` |
| wiring | generated/static host data | bridge process alive → `hardware` | target-device HAL scope required; otherwise 503 or explicit `synthetic` |
| calibration | injected synthetic samples | already forced `synthetic` | stays diagnostic until a real HAL producer exists |
| actuator sweep | generated trace | already forced `synthetic` | stays diagnostic until a real HAL producer exists |
| power | generated BMS/power values | already forced `synthetic` | stays diagnostic until a real HAL producer exists |
| comms | synthetic RF approximation | retired with HTTP 410 | remains retired |

The current `BridgeDaemon` reports `source_scope="host-process counters + mock HAL"`. Only the exact scope `device-hal-measurements`, together with a live producer, can satisfy `has_real_hal_evidence()`.

## Physical/build readiness

| Board | BSP status | Driver coverage | Physical validation |
|---|---|---:|---|
| Pixhawk 6X | `prototyped` | 19.05% (4/21 slots) | `catalog_only`, no JIHAD HIL evidence |
| MicoAir H743 | `prototyped` | 31.58% (6/19 slots) | `catalog_only`, no JIHAD HIL evidence |
| Badr3 H753 | `draft` | 23.53% (4/17 slots) | `catalog_only`, PCB not fabricated |

Consequently no board may be presented as HIL-ready or flight-validated. Host materialization and compilation prove deterministic input influence only; they do not raise the physical validation level.

## Baseline defects locked by tests

1. Zero direct ID overlap, fixture coverage for every old ID, and explicit mapped/retired/unmappable results without runtime aliases.
2. Duplicate/dangling canonical IDs fail catalog construction.
3. Reload and exact `If-Match` protect the durable configuration.
4. Endpoint/address edits change the topology fingerprint and invalidate evidence/build/signature.
5. Driver/protocol/endpoint A/B changes alter generated source/object bytes.
6. A live mock bridge cannot turn inventory or wiring into hardware evidence.
7. Generic workflow approval rejects browser readiness booleans and verifies the exact server-signed configuration identity.
