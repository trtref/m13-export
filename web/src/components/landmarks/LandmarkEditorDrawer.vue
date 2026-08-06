<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { AlertTriangle, Check, Copy, Loader2, X } from "lucide-vue-next";
import { checkPublicLandmarkDuplicates } from "@/api/publicLandmarks";
import type {
  DuplicateCandidate,
  LandmarkGeometry,
  PublicLandmark,
  PublicLandmarkCreate,
  PublicLandmarkMeta,
} from "@/types/publicLandmark";
import { t, useLocale } from "@/i18n/useI18n";

const props = defineProps<{
  open: boolean;
  meta: PublicLandmarkMeta | null;
  landmark?: PublicLandmark | null;
  initialPoint?: { lat: number; lon: number } | null;
  saving?: boolean;
  serverError?: string | null;
}>();
const locale = useLocale();
const emit = defineEmits<{
  close: [];
  save: [payload: PublicLandmarkCreate];
}>();

const form = reactive({
  geometryType: "Point" as LandmarkGeometry["type"],
  lat: 24.7136,
  lon: 46.6753,
  geometryCoordinatesJson: "",
  nameAr: "",
  nameEn: "",
  category: "public_administration",
  subtype: "",
  countryCode: "SA",
  admin1Code: "",
  admin2Code: "",
  locality: "",
  description: "",
  alternateNames: "",
  tags: "",
  locationAccuracyM: 25,
  confidence: 0.5,
  verificationState: "unverified_user_entry",
  publicationState: "draft",
  visibility: "team",
  status: "unknown",
  publicAccess: "",
  sourceId: "user",
  externalId: "",
  sourceUrl: "local://user",
  sourceUpdatedAt: "",
  changeNote: "initial create",
});
const duplicates = ref<DuplicateCandidate[]>([]);
const checkingDuplicates = ref(false);
const duplicateSignature = ref<string | null>(null);
const duplicatesAcknowledged = ref(false);
const formError = ref<string | null>(null);
const isEditing = computed(() => Boolean(props.landmark));
const groupedCategories = computed(() =>
  (props.meta?.domains ?? []).map((domainName) => ({
    domain: domainName,
    categories: (props.meta?.categories ?? []).filter(
      (categoryName) =>
        props.meta?.categoryDomains[categoryName] === domainName,
    ),
  })),
);
const selectedDomain = computed(
  () =>
    props.meta?.categoryDomains[
      form.category as PublicLandmarkCreate["category"]
    ],
);
const GEOMETRY_COORDINATES_EXAMPLES = {
  LineString: "[[44,15],[44.2,15.2]]",
  MultiLineString: "[[[44,15],[44.2,15.2]],[[44.4,15.4],[44.6,15.6]]]",
  Polygon:
    "[[[46.67,24.71],[46.68,24.71],[46.68,24.72],[46.67,24.71]]]",
  MultiPolygon:
    "[[[[46.67,24.71],[46.68,24.71],[46.68,24.72],[46.67,24.71]]]]",
} as const;
const geometryCoordinatesExample = computed(() =>
  form.geometryType === "Point"
    ? ""
    : GEOMETRY_COORDINATES_EXAMPLES[form.geometryType],
);

function list(value: string): string[] {
  return value
    .split(",")
    .map((entry) => entry.trim())
    .filter(Boolean);
}

function reset(): void {
  const item = props.landmark;
  const point = props.initialPoint;
  form.geometryType = item?.geometry.type ?? "Point";
  form.nameAr = item?.nameAr ?? "";
  form.nameEn = item?.nameEn ?? "";
  form.category = item?.category ?? "public_administration";
  form.subtype = item?.subtype ?? "";
  form.countryCode = item?.countryCode ?? "SA";
  form.admin1Code = item?.admin1Code ?? "";
  form.admin2Code = item?.admin2Code ?? "";
  form.locality = item?.locality ?? "";
  form.description = item?.description ?? "";
  form.alternateNames = item?.alternateNames.join(", ") ?? "";
  form.tags = item?.tags.join(", ") ?? "";
  form.locationAccuracyM = item?.locationAccuracyM ?? 25;
  form.confidence = item?.confidence ?? 0.5;
  form.verificationState = item?.verificationState ?? "unverified_user_entry";
  form.publicationState =
    item?.publicationState === "archived"
      ? "draft"
      : (item?.publicationState ?? "draft");
  form.visibility = item?.visibility ?? "team";
  form.status = item?.status ?? "unknown";
  form.publicAccess =
    item?.publicAccess == null ? "" : String(item.publicAccess);
  const source = item?.sources[0];
  form.sourceId = source?.sourceId ?? "user";
  form.externalId = source?.externalId ?? "";
  form.sourceUrl = source?.sourceUrl ?? "local://user";
  form.sourceUpdatedAt = source?.sourceUpdatedAt ?? "";
  form.changeNote = item ? "catalogue record updated" : "initial create";
  form.lat = point?.lat ?? item?.centroidLat ?? 24.7136;
  form.lon = point?.lon ?? item?.centroidLon ?? 46.6753;
  form.geometryCoordinatesJson = item
    ? JSON.stringify(item.geometry.coordinates)
    : "";
  duplicates.value = [];
  duplicateSignature.value = null;
  duplicatesAcknowledged.value = false;
  formError.value = null;
}

watch(
  () => [
    props.open,
    props.landmark?.id,
    props.initialPoint?.lat,
    props.initialPoint?.lon,
  ],
  () => {
    if (props.open) reset();
  },
  { immediate: true },
);

function geometry(): LandmarkGeometry {
  if (form.geometryType === "Point")
    return { type: "Point", coordinates: [Number(form.lon), Number(form.lat)] };
  const coordinates = JSON.parse(form.geometryCoordinatesJson) as unknown;
  if (!Array.isArray(coordinates))
    throw new Error(t("landmarks.invalidGeometryCoordinates"));
  return { type: form.geometryType, coordinates };
}

function centroidForDuplicate(nextGeometry: LandmarkGeometry): {
  lat: number;
  lon: number;
} {
  if (nextGeometry.type === "Point") {
    const [lon, lat] = nextGeometry.coordinates as number[];
    return { lat, lon };
  }
  let positions: number[][] = [];
  if (nextGeometry.type === "LineString")
    positions = nextGeometry.coordinates as number[][];
  else if (nextGeometry.type === "MultiLineString")
    positions = (nextGeometry.coordinates as number[][][]).flatMap(
      (line) => line,
    );
  else if (nextGeometry.type === "Polygon")
    positions = (nextGeometry.coordinates as number[][][]).flatMap(
      (ring) => ring,
    );
  else
    positions = (nextGeometry.coordinates as number[][][][]).flatMap(
      (polygon) => polygon.flatMap((ring) => ring),
    );
  if (
    !positions.length ||
    positions.some(
      (position) =>
        !Array.isArray(position) ||
        position.length < 2 ||
        !Number.isFinite(position[0]) ||
        !Number.isFinite(position[1]),
    )
  )
    throw new Error(t("landmarks.invalidGeometryCoordinates"));
  return {
    lon:
      positions.reduce((sum, position) => sum + position[0], 0) /
      positions.length,
    lat:
      positions.reduce((sum, position) => sum + position[1], 0) /
      positions.length,
  };
}

function payload(nextGeometry: LandmarkGeometry): PublicLandmarkCreate {
  return {
    category: form.category as PublicLandmarkCreate["category"],
    subtype: form.subtype || null,
    nameAr: form.nameAr.trim(),
    nameEn: form.nameEn.trim() || null,
    alternateNames: list(form.alternateNames),
    description: form.description.trim() || null,
    countryCode: form.countryCode as PublicLandmarkCreate["countryCode"],
    admin1Code: form.admin1Code || null,
    admin2Code: form.admin2Code || null,
    locality: form.locality || null,
    geometry: nextGeometry,
    locationAccuracyM: Number(form.locationAccuracyM),
    confidence: Number(form.confidence),
    verificationState:
      form.verificationState as PublicLandmarkCreate["verificationState"],
    visibility: form.visibility as PublicLandmarkCreate["visibility"],
    publicationState:
      form.publicationState as PublicLandmarkCreate["publicationState"],
    publicAccess:
      form.publicAccess === "" ? null : form.publicAccess === "true",
    status: form.status as PublicLandmarkCreate["status"],
    tags: list(form.tags),
    source: {
      sourceId: form.sourceId,
      externalId: form.externalId || null,
      sourceUrl: form.sourceUrl.trim(),
      sourceUpdatedAt: form.sourceUpdatedAt || null,
      attributes: {},
    },
    changeNote: form.changeNote.trim(),
  };
}

async function submit(): Promise<void> {
  formError.value = null;
  try {
    if (
      !form.nameAr.trim() ||
      !form.sourceUrl.trim() ||
      !form.changeNote.trim()
    )
      throw new Error(t("landmarks.requiredError"));
    const nextGeometry = geometry();
    const body = payload(nextGeometry);
    if (!isEditing.value) {
      const center = centroidForDuplicate(nextGeometry);
      const signature = JSON.stringify([
        body.nameAr,
        body.category,
        center.lat,
        center.lon,
      ]);
      if (duplicateSignature.value !== signature) {
        checkingDuplicates.value = true;
        duplicates.value = await checkPublicLandmarkDuplicates({
          name: body.nameAr,
          category: body.category,
          ...center,
          radiusM: 250,
        });
        duplicateSignature.value = signature;
        duplicatesAcknowledged.value = duplicates.value.length === 0;
      }
      if (duplicates.value.length && !duplicatesAcknowledged.value) return;
    }
    emit("save", body);
  } catch (error) {
    formError.value = error instanceof Error ? error.message : String(error);
  } finally {
    checkingDuplicates.value = false;
  }
}
</script>

<template>
  <Transition
    enter-active-class="transition duration-200"
    enter-from-class="opacity-0 translate-x-4"
    leave-active-class="transition duration-150"
    leave-to-class="opacity-0 translate-x-4"
  >
    <aside
      v-if="open"
      class="fixed inset-0 z-[70] flex flex-col border-s border-line bg-graphite-panel shadow-elevated lg:inset-y-12 lg:start-auto lg:end-0 lg:w-[520px]"
      data-testid="landmark-editor"
      role="dialog"
      aria-modal="true"
    >
      <header
        class="flex items-center justify-between border-b border-line px-5 py-4"
      >
        <div>
          <p
            class="font-mono text-[9px] uppercase tracking-[0.2em] text-accent"
          >
            {{
              isEditing ? t("landmarks.editRecord") : t("landmarks.newRecord")
            }}
          </p>
          <h2 class="mt-1 text-lg font-semibold">
            {{ isEditing ? landmark?.nameAr : t("landmarks.addLandmark") }}
          </h2>
        </div>
        <button
          class="rounded p-2 text-text-muted hover:bg-white/5 hover:text-text-primary"
          :aria-label="t('common.close')"
          @click="$emit('close')"
        >
          <X :size="17" />
        </button>
      </header>

      <form
        class="min-h-0 flex-1 overflow-y-auto px-5 py-5"
        @submit.prevent="submit"
      >
        <fieldset class="editor-section">
          <legend>{{ t("landmarks.geometryAndIdentity") }}</legend>
          <div class="grid grid-cols-2 gap-3">
            <label><span>{{ t("landmarks.geometry") }}</span><select
              v-model="form.geometryType"
              data-testid="landmark-geometry-mode"
            >
              <option value="Point">Point</option>
              <option value="LineString">LineString</option>
              <option value="MultiLineString">MultiLineString</option>
              <option value="Polygon">Polygon</option>
              <option value="MultiPolygon">MultiPolygon</option>
            </select></label>
            <label><span>{{ t("landmarks.country") }}</span><select
              v-model="form.countryCode"
              data-testid="landmark-country"
            >
              <option
                v-for="(country, code) in meta?.countries"
                :key="code"
                :value="code"
              >
                {{ locale === "ar" ? country.nameAr : country.nameEn }}
              </option>
            </select></label>
            <template v-if="form.geometryType === 'Point'">
              <label><span>{{ t("landmarks.latitude") }}</span><input
                v-model.number="form.lat"
                type="number"
                min="-90"
                max="90"
                step="0.000001"
                class="font-mono"
                data-testid="landmark-lat"
              ></label>
              <label><span>{{ t("landmarks.longitude") }}</span><input
                v-model.number="form.lon"
                type="number"
                min="-180"
                max="180"
                step="0.000001"
                class="font-mono"
                data-testid="landmark-lon"
              ></label>
            </template>
            <label
              v-else
              class="col-span-2"
            ><span>{{ t("landmarks.geometryCoordinates") }}</span><textarea
              v-model="form.geometryCoordinatesJson"
              :placeholder="geometryCoordinatesExample"
              aria-describedby="landmark-geometry-coordinates-example"
              rows="4"
              class="font-mono text-[10px]"
              data-testid="landmark-geometry-coordinates-json"
            />
              <code
                id="landmark-geometry-coordinates-example"
                dir="ltr"
                class="mt-1 block break-all text-[9px] text-text-muted"
                data-testid="landmark-geometry-coordinates-example"
              >{{ geometryCoordinatesExample }}</code>
            </label>
            <label class="col-span-2"><span>{{ t("landmarks.nameAr") }} *</span><input
              v-model="form.nameAr"
              dir="rtl"
              required
              data-testid="landmark-name-ar"
            ></label>
            <label class="col-span-2"><span>{{ t("landmarks.nameEn") }}</span><input
              v-model="form.nameEn"
              dir="ltr"
            ></label>
            <label><span>{{ t("landmarks.category") }}</span><select
              v-model="form.category"
              data-testid="landmark-editor-category"
            >
              <optgroup
                v-for="group in groupedCategories"
                :key="group.domain"
                :label="t(`landmarks.domains.${group.domain}`)"
              >
                <option
                  v-for="item in group.categories"
                  :key="item"
                  :value="item"
                >
                  {{ t(`landmarks.categories.${item}`) }}
                </option>
              </optgroup>
            </select></label>
            <div data-testid="landmark-editor-domain">
              <span class="mb-1 block text-[10px] text-text-muted">{{
                t("landmarks.domain")
              }}</span>
              <p
                class="border border-line-strong bg-graphite-tint px-3 py-2 text-xs text-text-secondary"
              >
                {{
                  selectedDomain
                    ? t(`landmarks.domains.${selectedDomain}`)
                    : "—"
                }}
              </p>
            </div>
            <label><span>{{ t("landmarks.subtype") }}</span><input v-model="form.subtype"></label>
            <label><span>{{ t("landmarks.locality") }}</span><input v-model="form.locality"></label>
            <label><span>{{ t("landmarks.admin1") }}</span><input v-model="form.admin1Code"></label>
          </div>
        </fieldset>

        <fieldset class="editor-section">
          <legend>{{ t("landmarks.evidenceAndQuality") }}</legend>
          <div class="grid grid-cols-2 gap-3">
            <label><span>{{ t("landmarks.source") }}</span><select v-model="form.sourceId">
              <option
                v-for="source in meta?.sources"
                :key="source.id"
                :value="source.id"
              >
                T{{ source.sourceTier }} · {{ source.name }}
              </option>
            </select></label>
            <label><span>{{ t("landmarks.externalId") }}</span><input
              v-model="form.externalId"
              class="font-mono"
            ></label>
            <label class="col-span-2"><span>{{ t("landmarks.sourceUrl") }} *</span><input
              v-model="form.sourceUrl"
              required
              dir="ltr"
              type="url"
              data-testid="landmark-source-url"
            ></label>
            <label><span>{{ t("landmarks.accuracy") }}</span><input
              v-model.number="form.locationAccuracyM"
              type="number"
              min="0.1"
              max="100000"
              step="0.1"
            ></label>
            <label><span>{{ t("landmarks.confidence") }}</span><input
              v-model.number="form.confidence"
              type="number"
              min="0"
              max="1"
              step="0.01"
            ></label>
            <label><span>{{ t("landmarks.verification") }}</span><select v-model="form.verificationState">
              <option
                v-for="state in meta?.verificationStates"
                :key="state"
                :value="state"
              >
                {{ t(`landmarks.states.${state}`) }}
              </option>
            </select></label>
            <label><span>{{ t("landmarks.publication") }}</span><select v-model="form.publicationState">
              <option value="draft">{{ t("landmarks.states.draft") }}</option>
              <option value="reviewed">
                {{ t("landmarks.states.reviewed") }}
              </option>
              <option value="published">
                {{ t("landmarks.states.published") }}
              </option>
            </select></label>
            <label><span>{{ t("landmarks.visibility") }}</span><select v-model="form.visibility">
              <option value="private">
                {{ t("landmarks.states.private") }}
              </option>
              <option value="team">{{ t("landmarks.states.team") }}</option>
              <option value="public">
                {{ t("landmarks.states.public") }}
              </option>
            </select></label>
            <label><span>{{ t("landmarks.status") }}</span><select v-model="form.status">
              <option value="unknown">
                {{ t("landmarks.states.unknown") }}
              </option>
              <option value="active">
                {{ t("landmarks.states.active") }}
              </option>
              <option value="temporarily_closed">
                {{ t("landmarks.states.temporarily_closed") }}
              </option>
              <option value="closed">
                {{ t("landmarks.states.closed") }}
              </option>
            </select></label>
          </div>
        </fieldset>

        <fieldset class="editor-section">
          <legend>{{ t("landmarks.notes") }}</legend>
          <div class="space-y-3">
            <label><span>{{ t("landmarks.description") }}</span><textarea
              v-model="form.description"
              rows="3"
            />
            </label>
            <label><span>{{ t("landmarks.alternateNames") }}</span><input
              v-model="form.alternateNames"
              :placeholder="t('landmarks.commaSeparated')"
            ></label>
            <label><span>{{ t("landmarks.tags") }}</span><input
              v-model="form.tags"
              :placeholder="t('landmarks.commaSeparated')"
            ></label>
            <label><span>{{ t("landmarks.changeNote") }} *</span><input
              v-model="form.changeNote"
              required
            ></label>
          </div>
        </fieldset>

        <section
          v-if="duplicates.length"
          class="mb-5 border border-warning/30 bg-warning/[0.06] p-3"
          data-testid="duplicate-candidates"
        >
          <div
            class="mb-2 flex items-center gap-2 text-xs font-medium text-warning"
          >
            <Copy :size="13" />{{
              t("landmarks.duplicatesFound", { count: duplicates.length })
            }}
          </div>
          <button
            v-for="candidate in duplicates"
            :key="candidate.poi.id"
            type="button"
            class="block w-full border-t border-warning/15 py-2 text-start text-xs"
            @click="
              form.lat = candidate.poi.centroidLat;
              form.lon = candidate.poi.centroidLon;
            "
          >
            <span
              dir="auto"
              class="text-text-primary"
            >{{
              candidate.poi.nameAr
            }}</span><span class="ms-2 font-mono text-[10px] text-text-muted">{{ Math.round(candidate.distanceM) }} m</span>
          </button>
          <label class="mt-3 flex flex-row items-center gap-2"><input
            v-model="duplicatesAcknowledged"
            type="checkbox"
            class="h-3.5 w-3.5"
          ><span class="!mb-0">{{
            t("landmarks.acknowledgeDuplicate")
          }}</span></label>
        </section>

        <div
          v-if="formError || serverError"
          class="mb-4 flex gap-2 border border-danger/30 bg-danger/[0.07] p-3 text-xs text-danger"
          data-testid="landmark-editor-error"
        >
          <AlertTriangle
            :size="14"
            class="shrink-0"
          />{{
            serverError === "version-conflict"
              ? t("landmarks.versionConflict")
              : formError || serverError
          }}
        </div>
      </form>

      <footer
        class="flex items-center justify-end gap-2 border-t border-line bg-graphite-panel px-5 py-3"
      >
        <button
          type="button"
          class="secondary-button"
          @click="$emit('close')"
        >
          {{ t("common.cancel") }}
        </button>
        <button
          type="button"
          class="primary-button"
          :disabled="
            saving ||
              checkingDuplicates ||
              (duplicates.length > 0 && !duplicatesAcknowledged)
          "
          data-testid="landmark-save"
          @click="submit"
        >
          <Loader2
            v-if="saving || checkingDuplicates"
            :size="13"
            class="animate-spin"
          /><Check
            v-else
            :size="13"
          />
          {{
            checkingDuplicates
              ? t("landmarks.checkingDuplicates")
              : saving
                ? t("common.saving")
                : t("common.save")
          }}
        </button>
      </footer>
    </aside>
  </Transition>
</template>

<style scoped>
.editor-section {
  @apply mb-6 border-t border-line pt-4;
}
.editor-section legend {
  @apply pe-3 font-display text-[10px] font-semibold uppercase tracking-[0.16em] text-accent;
}
label {
  @apply flex flex-col;
}
label > span {
  @apply mb-1 text-[10px] font-medium text-text-muted;
}
input,
select,
textarea {
  @apply form-input w-full rounded border-line-strong bg-graphite-tint px-2.5 py-2 text-xs text-text-primary placeholder:text-text-muted focus:border-accent focus:ring-1 focus:ring-accent;
}
select {
  @apply form-select;
}
textarea {
  @apply form-textarea resize-y;
}
.primary-button {
  @apply inline-flex items-center gap-1.5 rounded bg-accent px-4 py-2 text-xs font-semibold text-graphite-deeper transition hover:bg-accent-glow disabled:cursor-not-allowed disabled:opacity-40;
}
.secondary-button {
  @apply rounded border border-line px-4 py-2 text-xs text-text-secondary hover:bg-white/5 hover:text-text-primary;
}
</style>
