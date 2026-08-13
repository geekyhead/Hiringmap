import type { JobSummary } from "@hiringmap/shared-types";

/** Deterministic colour per company, so a logo-less pin is still recognisable. */
export function monogramColor(slug: string): string {
  let hash = 0;
  for (let index = 0; index < slug.length; index += 1) {
    hash = (hash * 31 + slug.charCodeAt(index)) % 360;
  }
  return `hsl(${hash} 62% 45%)`;
}

export function initials(name: string): string {
  const words = name
    .replace(/[^\p{L}\p{N} ]/gu, " ")
    .split(/\s+/)
    .filter(Boolean);
  if (words.length === 0) return "?";
  if (words.length === 1) return words[0]!.slice(0, 2).toUpperCase();
  return `${words[0]![0]}${words[1]![0]}`.toUpperCase();
}

export function relativeDate(iso: string | null): string {
  if (!iso) return "Recently";
  const posted = new Date(iso).getTime();
  if (Number.isNaN(posted)) return "Recently";
  const days = Math.floor((Date.now() - posted) / 86_400_000);
  if (days <= 0) return "Today";
  if (days === 1) return "Yesterday";
  if (days < 7) return `${days} days ago`;
  if (days < 30) return `${Math.floor(days / 7)}w ago`;
  return `${Math.floor(days / 30)}mo ago`;
}

export function experienceLabel(job: JobSummary): string | null {
  const { experience_min_years: min, experience_max_years: max } = job;
  if (min == null && max == null) return null;
  if (min != null && max != null) return `${min}–${max} yrs`;
  if (min != null) return `${min}+ yrs`;
  return `Up to ${max} yrs`;
}

const LAKH = 100_000;
const CRORE = 10_000_000;

/** Indian salary conventions: lakhs and crores, not thousands and millions. */
export function salaryLabel(job: JobSummary): string | null {
  const min = job.salary_min ? Number(job.salary_min) : null;
  const max = job.salary_max ? Number(job.salary_max) : null;
  if (min == null && max == null) return null;

  const currency = job.salary_currency ?? "INR";
  const compact = (value: number): string => {
    if (currency !== "INR") {
      return value >= 1000 ? `${Math.round(value / 1000)}k` : String(Math.round(value));
    }
    if (value >= CRORE) return `${(value / CRORE).toFixed(1).replace(/\.0$/, "")}Cr`;
    if (value >= LAKH) return `${(value / LAKH).toFixed(1).replace(/\.0$/, "")}L`;
    return String(Math.round(value));
  };

  const symbol = currency === "INR" ? "₹" : `${currency} `;
  const period = job.salary_period === "year" ? "/yr" : job.salary_period ? `/${job.salary_period}` : "";
  if (min != null && max != null) return `${symbol}${compact(min)}–${compact(max)}${period}`;
  return `${symbol}${compact((min ?? max)!)}${period}`;
}

export function workModeLabel(mode: string | null): string | null {
  if (!mode) return null;
  return { onsite: "On-site", hybrid: "Hybrid", remote: "Remote" }[mode] ?? mode;
}
