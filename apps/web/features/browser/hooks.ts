"use client";

import { useQuery } from "@tanstack/react-query";

import { api, queryKeys } from "@/lib/api";

export const STATUS_REFRESH_MS = 10_000;
/** Faster while a site is cooling down, so the list empties soon after the wait ends. */
export const COOLDOWN_REFRESH_MS = 5_000;

export function useBrowserStatus(windowHours: number) {
  return useQuery({
    queryKey: queryKeys.browserStatus(windowHours),
    queryFn: () => api.browser.status(windowHours),
    refetchInterval: (query) =>
      query.state.data?.cooldowns.length ? COOLDOWN_REFRESH_MS : STATUS_REFRESH_MS,
  });
}
