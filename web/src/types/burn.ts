/**
 * Read-only Stage 8 containment navigation.
 *
 * These entries describe disclosure pages only. They carry no build, board,
 * signature, upload, certificate, or browser-persisted draft state.
 */
export interface BurnPageMeta {
  slug: string;
  routeName: string;
  number: string;
  title: string;
  shortLabel: string;
  hint: string;
  alwaysAccessible: true;
}

export const BURN_PAGES: readonly BurnPageMeta[] = Object.freeze([
  {
    slug: "target",
    routeName: "stage.burn.target",
    number: "8.1",
    title: "Board binding · contained",
    shortLabel: "Boundary",
    hint: "Board and firmware selection happen in a later lifecycle.",
    alwaysAccessible: true,
  },
  {
    slug: "build",
    routeName: "stage.burn.build",
    number: "8.2",
    title: "Build · contained",
    shortLabel: "Build",
    hint: "FlightExecution v2 cannot authorize a firmware build.",
    alwaysAccessible: true,
  },
  {
    slug: "sign",
    routeName: "stage.burn.sign",
    number: "8.3",
    title: "Sign · contained",
    shortLabel: "Sign",
    hint: "No release signature can be issued from v2.",
    alwaysAccessible: true,
  },
  {
    slug: "upload",
    routeName: "stage.burn.upload",
    number: "8.4",
    title: "Upload · contained",
    shortLabel: "Upload",
    hint: "No v2 payload can be transferred to a board.",
    alwaysAccessible: true,
  },
  {
    slug: "cert",
    routeName: "stage.burn.cert",
    number: "8.5",
    title: "Certificate · contained",
    shortLabel: "Certificate",
    hint: "No operational certificate can be issued from v2.",
    alwaysAccessible: true,
  },
] as const);

export const BURN_PAGE_BY_SLUG: Readonly<Record<string, BurnPageMeta>> =
  Object.freeze(
    Object.fromEntries(BURN_PAGES.map((page) => [page.slug, page])) as Record<
      string,
      BurnPageMeta
    >,
  );
