/**
 * Shared YAML serialisation config for all wizard drafts.
 *
 * Every wizard stage (vehicle, mission, GNC, sim, verify, validate,
 * burn, hardware) serialises its draft to YAML with identical
 * formatting options.  This module is the single source of truth
 * for those options — one place to change indent, line width, etc.
 *
 * @req SR-DSN-REUSABILITY-001 Rule #23 — shared-helper-first
 */
import yaml from 'js-yaml'

const WIZARD_YAML_OPTIONS: yaml.DumpOptions = {
  indent: 2,
  lineWidth: 100,
  noRefs: true,
  sortKeys: false,
}

/** Dump any wizard payload to YAML with the project-standard formatting. */
export function dumpWizardYaml(payload: Record<string, unknown>): string {
  return yaml.dump(payload, WIZARD_YAML_OPTIONS)
}

/** Sealed-artifact provenance for an exported wizard YAML preview. */
export interface YamlProvenance {
  /** Artifact kind shown in the banner, e.g. "vehicle" / "mission". */
  artifact: string
  /** Server-canonical signed hash, or null/undefined while unsigned. */
  signedHash?: string | null
  /** ISO timestamp the record was sealed, or null/undefined while unsigned. */
  signedAt?: string | null
}

/**
 * Provenance banner prepended to an EXPORTED wizard YAML so the file is
 * self-documenting OUTSIDE the app.
 *
 * Finding #3 closure (Rule #13 + #15): the review header used to claim the
 * `*.yaml` "becomes the truth that every downstream stage pins to", and the
 * Download button handed the operator a `<slug>-rocket_properties.yaml` that
 * looked authoritative. In reality the signed artifact is the server-
 * canonical record — SHA-256 over its camelCase JSON
 * (`vehicles.py::_draft_hash`) — and this YAML is a human-readable PREVIEW
 * the run pipeline never consumes. This banner states that plainly and pins
 * the sealed hash so the export is traceable to the signature. Mirrors the
 * catalog YAML "DO NOT EDIT — generated" provenance convention.
 *
 * The lines are YAML comments (`# …`), so a parser ignores them and the body
 * round-trips unchanged.
 *
 * @req SR-UX-WIZARD-REVIEW-001 Rule #13 + Rule #15
 */
export function wizardYamlProvenanceHeader(p: YamlProvenance): string {
  const status = p.signedHash
    ? `SEALED — SHA-256 ${p.signedHash}${p.signedAt ? ` (${p.signedAt})` : ''}`
    : 'UNSIGNED draft — not yet sealed'
  return (
    [
      `# PREVIEW — human-readable projection of the ${p.artifact} draft.`,
      '# The signed artifact is the server-canonical record (SHA-256 over its',
      '# camelCase JSON), NOT these bytes. Re-export after signing to capture',
      '# the sealed hash.',
      `# status: ${status}`,
    ].join('\n') + '\n\n'
  )
}
