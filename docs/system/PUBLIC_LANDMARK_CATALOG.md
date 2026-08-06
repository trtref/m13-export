# Sourced Landmark Catalogue

## Purpose and boundary

The sourced-landmark catalogue stores publicly documented civilian,
infrastructure, and security points of interest for map reference and data
stewardship. It is intentionally independent from the
mission target schema: catalogue endpoints do not mutate mission drafts and the
UI does not offer an action that copies catalogue coordinates into a mission.

Every returned record carries the derived wire facts `domain` and
`referenceOnly=true`. Neither is persisted in SQLite: both are derived from
the canonical backend category, so historical rows cannot drift and a
catalogue item can never become a mission target by changing stored flags.

The backend owns three closed domains through one exhaustive
`CATEGORY_DOMAIN` mapping:

- `civilian_public`: public administration, town halls, government service
  offices, universities, hospitals, schools, museums, and public libraries.
- `infrastructure`: transport stations, utility service centres, petroleum
  facilities/refineries/terminals/storage/wells/offshore platforms/pumping
  stations/pipelines, power plants, and electrical substations.
- `security_public`: `military_installation`, `military_camp`,
  `military_base`, `military_training_area`, `military_airfield`,
  `military_naval_base`, `security_checkpoint`,
  `military_logistics_facility`, and `military_danger_area`.

Unknown or umbrella values such as free-form `military` are rejected by the
wire schema rather than silently accepted. Security-domain membership means
only that the facility is documented by the cited public source.

## Regional coverage

The first supported country profiles are:

| ISO-3166 | Country |
|---|---|
| `YE` | Yemen |
| `OM` | Oman |
| `SA` | Saudi Arabia |
| `AE` | United Arab Emirates |
| `BH` | Bahrain |

Every landmark stores the country, optional first/second administrative
division codes, locality, Arabic and English names, alternate names, WGS84
geometry, uncertainty, confidence, verification state, and publication state.

## Storage

The current single-node deployment uses normalized SQLite tables plus an R*Tree
index:

- `pois` — canonical current landmark state.
- `poi_rtree` — spatial bounding-box index.
- `data_sources` — source/licence/attribution registry.
- `poi_source_assertions` — every source claim, raw hash, and retrieval time.
- `poi_revisions` — immutable version snapshots for every mutation.
- `poi_import_jobs` — durable GeoJSON/OSM import outcome history.

This is not the JSON-blob storage used by `missions.db`. The schema is already
normalized around GeoJSON/WGS84 and maps directly to PostGIS `geometry` plus a
GiST index when a multi-node deployment needs PostgreSQL.

The database path defaults to
`py_glue/m13_py/server/public_pois.db` and can be overridden with
`JIHAD_PUBLIC_POI_DB`.

## Sources and truth levels

The boot-time source registry includes the official national portals for the
five country profiles, GEOSA, OSM, Wikidata, and reviewed user submissions.
The source tier is provenance metadata, not an automatic truth claim. Each
dataset's licence and permitted reuse must still be checked at import time.

An official source assertion may use `verification_state=official_source`.
OSM/Wikidata imports are `community_sourced`. User submissions begin as
`unverified_user_entry` unless a reviewer changes the state with an explicit
revision note.

## HTTP surface

All paths are under `/api/public-pois`:

- `GET /meta` — countries, domains, category-domain mapping, states, and source registry.
- `GET /` — composable text/country/domain/category/bbox/near search with pagination.
- `POST /` — create a landmark (`engineer` role).
- `POST /duplicates` — name/category/distance duplicate candidates.
- `GET /{id}` — full record with source assertions.
- `PATCH /{id}` — version-checked update (`expectedVersion`).
- `POST /{id}/publish` — publish a reviewed record.
- `POST /{id}/archive` — non-destructive removal from normal search.
- `GET /{id}/revisions` — immutable revision metadata.
- `POST /import/geojson` — idempotent source/external-ID bulk import.
- `POST /import/osm` — bounded publicly documented reference-data Overpass import.
- `GET /import/jobs` — durable import history.

Mutations require a bearer token with the `engineer` role. Reads are public so
the map can be used as a reference catalogue. A stale `expectedVersion` returns
HTTP 409 and never overwrites a concurrent edit.

## Import contract

GeoJSON imports accept at most 5,000 features. Each feature must have a valid
`Point`, `LineString`, `MultiLineString`, `Polygon`, or `MultiPolygon`, a name,
and a registered source. Geometry validation is type-specific: lines need at
least two finite WGS84 positions, polygon rings need at least four positions
and explicit closure, and multi-geometries must contain a non-empty valid child
set. Bounding boxes and the deterministic centroid (arithmetic mean of all
validated vertices) are derived for every supported type. `GeometryCollection`
is rejected with HTTP 422 because the current R*Tree/map/editor pipeline does
not provide a single safe mixed-geometry contract. `MultiPoint` is also an
explicitly unsupported 422 boundary: no current landmark category needs one
record to own unrelated points, and the editor's source/identity/revision
semantics would be ambiguous. Import such data as separate sourced `Point`
records instead.

The
source/external-ID pair is the idempotency key: a later import refreshes the
existing landmark and appends a revision rather than duplicating it.

OSM imports are restricted to a maximum bounding-box area of one square degree
per request and query only the closed sourced-reference selectors. The public Overpass endpoint
is a network dependency; a timeout or invalid response is returned as HTTP 502,
never as an empty successful scan.

The catalogue page exposes this as **Scan this map area**. The operator first
chooses one of the supported countries and zooms the map to at most one square
degree. The browser sends the WGS84 extent to the backend, the backend performs
the allow-listed Overpass query, persists the idempotent results and import job,
then the page refreshes from SQLite. The browser never treats transient map
graphics as discovered records.

The OSM adapter maps public tags deterministically: `barracks` → camp,
`base` → base, `training_area` → training area, `airfield` → airfield,
`naval_base` → naval base, `checkpoint`/`guard_post` → checkpoint,
`depot`/`logistics` → logistics facility, and `range`/`danger_area` → danger
area. A named generic `landuse=military` or otherwise unrecognized named
`military=*` record becomes `military_installation`. The original OSM URL,
tags, retrieval time, ODbL licence, and raw-payload SHA-256 remain attached.
Security imports default to `publicAccess=false` unless the public source
explicitly declares public/permissive access; this does not limit their
visibility as sourced reference records.

Named petroleum and power infrastructure uses the same evidence contract.
The adapter maps `industrial=refinery|petroleum_terminal|oil`, named petroleum
wells, petroleum-evidenced offshore platforms/pumping stations/storage tanks,
and named `power=plant|substation` into the closed infrastructure taxonomy.
Ambiguous platforms, pumps, tanks, or pipelines without
oil/gas/fuel/hydrocarbon evidence
are not classified as petroleum. `plant:source` is retained as subtype and raw
provenance. Potentially numerous classes require `name` in the bounded
Overpass query. Named `man_made=pipeline` ways are requested only with a closed
petroleum/gas `substance` selector and always remain `LineString` geometries,
including closed network loops; they are never reinterpreted as polygons.

On Mission page 2.5, the former animated target-search control is replaced by
a link to this sourced catalogue. Opening or selecting a catalogue row remains
read-only with respect to the mission draft; no landmark coordinate is copied
into an operational target field.

Official portal exports that are not already GeoJSON should be transformed by
an audited adapter outside the HTTP handler, retaining the dataset URL, licence,
source update time, and original external identifier in every feature.

## Accuracy semantics

`location_accuracy_m` is mandatory and represents positional uncertainty.
`confidence` represents confidence in the merged record. Neither field is a
claim that a landmark is current. The UI always displays source, retrieval
time, verification state, accuracy, and publication state next to the value.
