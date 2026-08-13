/**
 * Server-side fetches for the SEO pages.
 *
 * Separate from `lib/api.ts` because these run on the server, need Next's
 * cache semantics, and must return null rather than throw so a page can render
 * a proper 404 instead of a stack trace.
 */

import type { CompanyDetail, JobDetail } from "@hiringmap/shared-types";

function apiBase(): string {
  const raw = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";
  return raw.endsWith("/") ? raw.slice(0, -1) : raw;
}

/** Job data changes on a crawl cadence, not per request. */
const REVALIDATE_SECONDS = 300;

async function getJson<T>(path: string): Promise<T | null> {
  try {
    const response = await fetch(`${apiBase()}${path}`, {
      next: { revalidate: REVALIDATE_SECONDS },
      headers: { Accept: "application/json" },
    });
    if (!response.ok) return null;
    return (await response.json()) as T;
  } catch {
    // A build or ISR revalidation must not fail because the API is briefly
    // unreachable; the page renders its not-found state instead.
    return null;
  }
}

export function getCompany(slug: string, locationId?: number): Promise<CompanyDetail | null> {
  const query = locationId != null ? `?location_id=${locationId}` : "";
  return getJson<CompanyDetail>(`/api/v1/companies/${encodeURIComponent(slug)}${query}`);
}

export function getJob(id: number): Promise<JobDetail | null> {
  return getJson<JobDetail>(`/api/v1/jobs/${id}`);
}

export function absoluteApplyUrl(applyPath: string): string {
  return `${apiBase()}${applyPath}`;
}
