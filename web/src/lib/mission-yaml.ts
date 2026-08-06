import type { SimulationScenarioDraft } from "@/types/simulationScenario";
import {
  dumpWizardYaml,
  wizardYamlProvenanceHeader,
  type YamlProvenance,
} from "./wizard-yaml";

/**
 * Serialize the mission draft to the engine-friendly `mission.yaml` shape
 * (DESIGN_VISION §4 + §15.4). Unknown fields stay as sentinels until // allow-todo: doc comment describing sentinel pattern
 * their respective pages are wired.
 *
 * `provenance` is opt-in (finding #3): the wizard UI passes it so the
 * exported file declares it is a PREVIEW, not the signed bytes; callers
 * that only need the body (tests) omit it and get the bare YAML.
 */
export function missionDraftToYaml(
  draft: SimulationScenarioDraft,
  provenance?: YamlProvenance,
): string {
  const payload = {
    mission_type: draft.missionType,
    launch_site: draft.launchSite,
    launch_setup: draft.launchSetup,
    target_type: draft.targetType,
    target: draft.target,
    trajectory: draft.trajectory ?? "# TODO: from Page 2.9",
    environment: draft.environment ?? "# TODO: from Page 2.6",
    constraints: draft.constraints ?? "# TODO: from Page 2.7",
    success: draft.success ?? "# TODO: from Page 2.8",
    created_at: draft.createdAt,
    last_edited_at: draft.lastEditedAt,
  };
  const body = dumpWizardYaml(payload);
  return provenance ? wizardYamlProvenanceHeader(provenance) + body : body;
}
