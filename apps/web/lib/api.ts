import type {
  CompanyDetail,
  FiltersMeta,
  JobDetail,
  JobFilterState,
  MapPinsResponse,
  PlaceSuggestion,
  RoleSuggestion,
} from "@hiringmap/shared-types";

import { getEnv } from "./env";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${getEnv().apiBaseUrl}${path}`, {
    ...init,
    headers: { Accept: "application/json", ...(init?.headers ?? {}) },
  });

  if (!response.ok) {
    const detail = await response.text().catch(() => "");
    throw new ApiError(response.status, detail || `Request failed: ${response.status}`);
  }
  return (await response.json()) as T;
}

/** Filters as query params, in the exact shape the API expects. */
export function filterParams(filters: Partial<JobFilterState>): URLSearchParams {
  const params = new URLSearchParams();
  for (const domain of filters.domain ?? []) params.append("domain", domain);
  for (const mode of filters.workMode ?? []) params.append("work_mode", mode);
  if (filters.experienceBand) params.set("experience_band", filters.experienceBand);
  if (filters.postedWithinDays != null) {
    params.set("posted_within_days", String(filters.postedWithinDays));
  }
  if (filters.hasSalary) params.set("has_salary", "true");
  if (filters.q?.trim()) params.set("q", filters.q.trim());
  return params;
}

export type Bbox = { minLng: number; minLat: number; maxLng: number; maxLat: number };

export async function fetchMapPins(
  bbox: Bbox,
  zoom: number,
  filters: Partial<JobFilterState>,
  signal?: AbortSignal,
): Promise<MapPinsResponse> {
  const params = filterParams(filters);
  params.set(
    "bbox",
    [bbox.minLng, bbox.minLat, bbox.maxLng, bbox.maxLat].map((n) => n.toFixed(5)).join(","),
  );
  params.set("zoom", String(Math.round(zoom)));
  return request<MapPinsResponse>(`/api/v1/map/pins?${params.toString()}`, { signal: signal ?? null });
}

export async function fetchCompany(
  slug: string,
  locationId?: number | null,
  filters: Partial<JobFilterState> = {},
  signal?: AbortSignal,
): Promise<CompanyDetail> {
  const params = filterParams(filters);
  if (locationId != null) params.set("location_id", String(locationId));
  const query = params.toString();
  return request<CompanyDetail>(
    `/api/v1/companies/${encodeURIComponent(slug)}${query ? `?${query}` : ""}`,
    { signal: signal ?? null },
  );
}

export async function fetchJob(id: number, signal?: AbortSignal): Promise<JobDetail> {
  return request<JobDetail>(`/api/v1/jobs/${id}`, { signal: signal ?? null });
}

export async function fetchFiltersMeta(signal?: AbortSignal): Promise<FiltersMeta> {
  return request<FiltersMeta>("/api/v1/meta/filters", { signal: signal ?? null });
}

export async function searchRoles(q: string, signal?: AbortSignal): Promise<RoleSuggestion[]> {
  // The endpoint requires two characters; asking sooner just 422s.
  if (q.trim().length < 2) return [];
  return request<RoleSuggestion[]>(`/api/v1/search/roles?q=${encodeURIComponent(q.trim())}`, {
    signal: signal ?? null,
  });
}

export async function searchPlaces(q: string, signal?: AbortSignal): Promise<PlaceSuggestion[]> {
  if (!q.trim()) return [];
  return request<PlaceSuggestion[]>(
    `/api/v1/search/places?q=${encodeURIComponent(q.trim())}`,
    { signal: signal ?? null },
  );
}

/** Absolute URL for the apply redirect, for opening in a new tab. */
export function applyUrl(applyPath: string): string {
  return `${getEnv().apiBaseUrl}${applyPath}`;
}
