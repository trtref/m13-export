import type { ValidateDraft } from '@/types/validate'
import { dumpWizardYaml } from './wizard-yaml'

/**
 * Pretty-print the validate draft for the Page 7.5 preview.
 *
 * Includes the aggregated job/audit metadata so the YAML carries the
 * same information the operator sees in the verdict header.
 */
export function validateDraftToYaml(draft: ValidateDraft): string {
  return dumpWizardYaml({
    created_at: draft.createdAt,
    last_edited_at: draft.lastEditedAt,
    last_aggregate_job_id: draft.lastAggregateJobId,
    last_overall_status: draft.lastOverallStatus,
    last_audit_id: draft.lastAuditId,
    probes: draft.suites,
  })
}
