import type { RouteLocationNormalizedLoaded } from 'vue-router'

export function routeViewKey(route: RouteLocationNormalizedLoaded): string {
  const topLevelRecord = route.matched[0]
  if (route.matched.length > 1 && topLevelRecord) {
    return topLevelRecord.path
  }
  return route.fullPath
}
