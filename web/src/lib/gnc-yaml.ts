import type { GncDraft } from '@/types/gnc'
import { dumpWizardYaml } from './wizard-yaml'

/**
 * Serialize the GNC draft to engine-friendly `gnc.yaml`.
 *
 * J-R7.FINDING8-SIBLING (Rule #15 root-cause + Rule #36 output provenance):
 * 3 operator-authored fields were silently dropped from the export
 * (`autothrottle` from J-ATH, `seeker`
 * from J-ARCH-SEEKER-MOVE, `actuators` from J-ARCH-TVC-RCS-MOVE) because
 * the J-ATH / J-ARCH-* sessions added them to `GncDraft` but forgot to
 * wire them into the exporter. Page 3.7 Review's `copyYaml` clipboard +
 * `downloadYaml` file therefore handed colleagues a YAML that looked
 * identical to a default run even after the operator authored an
 * autothrottle PI, picked a seeker design, or chose an actuator subsystem.
 * Discovered during Finding #8's mandatory Rule #15 audit ("if the same
 * bug appeared tomorrow in a sibling file, would the fix prevent it?" —
 * the answer was YES, the bug ALREADY existed in this sibling).
 */
export function gncDraftToYaml(draft: GncDraft): string {
  return dumpWizardYaml({
    sensors: draft.sensors ?? '# TODO: from Page 3.1',
    navigation: draft.navigation ?? '# TODO: from Page 3.2',
    guidance: draft.guidance ?? '# TODO: from Page 3.3',
    // J-R7.FINDING8-SIBLING — speed-hold autothrottle (air-breathing
    // cruise only, J-ATH). null ⇒ not enabled (legitimate end-state).
    autothrottle: draft.autothrottle ?? null,
    // J-R7.FINDING8-SIBLING — seeker design (Page 3.3b, J-ARCH-SEEKER-
    // MOVE). null ⇒ strap-down legacy path (bit-exact backward compat).
    seeker: draft.seeker ?? null,
    control: draft.control ?? '# TODO: from Page 3.4',
    allocation: draft.allocation ?? '# TODO: from Page 3.5',
    // J-R7.FINDING8-SIBLING — actuator subsystems (TVC/RCS, J-ARCH-TVC-
    // RCS-MOVE). null ⇒ default actuator wiring.
    actuators: draft.actuators ?? null,
    discreteCommands:
      draft.discreteCommands ?? '# TODO: configure logical stage commands',
    // J-D2.TUNING-DELETE — the `tuning: '# TODO: from Page 3.6'` line was
    // removed with the dead GncDraft.tuning slot.
    // J-FAULT.* fault-injection holders (taxonomies C–I). Each was added to
    // GncDraft by its phase session but not wired into this exporter — the
    // SAME Rule #15 sibling-drift / Rule #36 output gap the autothrottle/
    // seeker/actuators block above closed. null ⇒ no fault armed (Rule #20
    // byte-exact). Emitted under their camelCase keys (the wizard-yaml
    // completeness contract maps an un-renamed draft field to the identical
    // YAML key).
    pogoFault: draft.pogoFault ?? null,
    recontactFault: draft.recontactFault ?? null,
    plumeImpingementFault: draft.plumeImpingementFault ?? null,
    tumbleFault: draft.tumbleFault ?? null,
    separationFault: draft.separationFault ?? null,
    engineFaults: draft.engineFaults ?? null,
    fcsFault: draft.fcsFault ?? null,
    commsFault: draft.commsFault ?? null,
    powerFault: draft.powerFault ?? null,
    environmentFault: draft.environmentFault ?? null,
    created_at: draft.createdAt,
    last_edited_at: draft.lastEditedAt,
  })
}
