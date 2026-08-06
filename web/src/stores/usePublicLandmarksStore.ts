import { computed, ref } from "vue";
import { defineStore } from "pinia";
import {
  archivePublicLandmark,
  createPublicLandmark,
  getPublicLandmarkMeta,
  importPublicLandmarksFromOsm,
  listPublicLandmarks,
  updatePublicLandmark,
} from "@/api/publicLandmarks";
import type {
  LandmarkBbox,
  LandmarkPublicationState,
  PublicLandmark,
  PublicLandmarkCategory,
  PublicLandmarkCountryCode,
  PublicLandmarkDomain,
  PublicLandmarkCreate,
  PublicLandmarkMeta,
  PublicLandmarkImportResponse,
  PublicLandmarkPatch,
} from "@/types/publicLandmark";
import { PublicLandmarkVersionConflictError } from "@/types/publicLandmark";

function errorMessage(error: unknown): string {
  if (error instanceof PublicLandmarkVersionConflictError)
    return "version-conflict";
  if (typeof error === "object" && error !== null && "response" in error) {
    const detail = (error as { response?: { data?: { detail?: unknown } } })
      .response?.data?.detail;
    if (typeof detail === "string") return detail;
  }
  return error instanceof Error ? error.message : String(error);
}

export const usePublicLandmarksStore = defineStore("public-landmarks", () => {
  const items = ref<PublicLandmark[]>([]);
  const total = ref(0);
  const meta = ref<PublicLandmarkMeta | null>(null);
  const selectedId = ref<string | null>(null);
  const query = ref("");
  const countryCode = ref<PublicLandmarkCountryCode | "">("");
  const category = ref<PublicLandmarkCategory | "">("");
  const domain = ref<PublicLandmarkDomain | "">("");
  const publicationState = ref<LandmarkPublicationState | "">("");
  const includeArchived = ref(false);
  const bbox = ref<LandmarkBbox | null>(null);
  const loading = ref(false);
  const saving = ref(false);
  const scanning = ref(false);
  const scanResult = ref<PublicLandmarkImportResponse | null>(null);
  const scanError = ref<string | null>(null);
  const error = ref<string | null>(null);
  const mutationError = ref<string | null>(null);
  let searchGeneration = 0;

  const selected = computed(
    () => items.value.find((item) => item.id === selectedId.value) ?? null,
  );

  async function loadMeta(): Promise<void> {
    try {
      meta.value = await getPublicLandmarkMeta();
    } catch (cause) {
      error.value = errorMessage(cause);
      throw cause;
    }
  }

  async function search(): Promise<void> {
    const generation = ++searchGeneration;
    loading.value = true;
    error.value = null;
    try {
      const result = await listPublicLandmarks({
        q: query.value,
        countryCode: countryCode.value,
        category: category.value,
        domain: domain.value,
        publicationState: publicationState.value,
        includeArchived: includeArchived.value,
        bbox: bbox.value,
      });
      if (generation !== searchGeneration) return;
      items.value = result.items;
      total.value = result.total;
      if (
        selectedId.value &&
        !items.value.some((item) => item.id === selectedId.value)
      ) {
        selectedId.value = null;
      }
    } catch (cause) {
      if (generation !== searchGeneration) return;
      error.value = errorMessage(cause);
    } finally {
      if (generation === searchGeneration) loading.value = false;
    }
  }

  function setBbox(next: LandmarkBbox): void {
    bbox.value = next;
  }

  function clearBbox(): void {
    bbox.value = null;
  }

  function resetFilters(): void {
    query.value = "";
    countryCode.value = "";
    domain.value = "";
    category.value = "";
    publicationState.value = "";
    includeArchived.value = false;
    bbox.value = null;
  }

  function select(id: string | null): void {
    selectedId.value = id;
  }

  async function create(body: PublicLandmarkCreate): Promise<PublicLandmark> {
    saving.value = true;
    mutationError.value = null;
    try {
      const saved = await createPublicLandmark(body);
      await search();
      selectedId.value = saved.id;
      return saved;
    } catch (cause) {
      mutationError.value = errorMessage(cause);
      throw cause;
    } finally {
      saving.value = false;
    }
  }

  async function update(
    id: string,
    body: PublicLandmarkPatch,
  ): Promise<PublicLandmark> {
    saving.value = true;
    mutationError.value = null;
    try {
      const saved = await updatePublicLandmark(id, body);
      await search();
      selectedId.value = saved.id;
      return saved;
    } catch (cause) {
      mutationError.value = errorMessage(cause);
      throw cause;
    } finally {
      saving.value = false;
    }
  }

  async function archive(
    id: string,
    expectedVersion: number,
  ): Promise<PublicLandmark> {
    saving.value = true;
    mutationError.value = null;
    try {
      const saved = await archivePublicLandmark(id, expectedVersion);
      selectedId.value = null;
      await search();
      return saved;
    } catch (cause) {
      mutationError.value = errorMessage(cause);
      throw cause;
    } finally {
      saving.value = false;
    }
  }

  async function scanCurrentArea(): Promise<PublicLandmarkImportResponse> {
    if (!bbox.value || !countryCode.value)
      throw new Error("country-and-map-extent-required");
    scanning.value = true;
    scanError.value = null;
    scanResult.value = null;
    try {
      const result = await importPublicLandmarksFromOsm({
        countryCode: countryCode.value,
        ...bbox.value,
        publicationState: "reviewed",
      });
      scanResult.value = result;
      await search();
      return result;
    } catch (cause) {
      scanError.value = errorMessage(cause);
      throw cause;
    } finally {
      scanning.value = false;
    }
  }

  return {
    items,
    total,
    meta,
    selectedId,
    selected,
    query,
    countryCode,
    category,
    domain,
    publicationState,
    includeArchived,
    bbox,
    loading,
    saving,
    scanning,
    scanResult,
    scanError,
    error,
    mutationError,
    loadMeta,
    search,
    setBbox,
    clearBbox,
    resetFilters,
    select,
    create,
    update,
    archive,
    scanCurrentArea,
  };
});
