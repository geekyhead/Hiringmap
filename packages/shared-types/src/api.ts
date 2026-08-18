/**
 * The API contract, mirroring `apps/api/src/hiringmap/api/schemas.py`.
 *
 * Hand-written rather than generated: the surface is small, and a generator
 * would pull in a build step for the sake of a hundred lines. If it grows past
 * that, generate it from `/openapi.json` instead of maintaining this by hand.
 */

import type {
  CompanySizeBucket,
  Domain,
  EmploymentType,
  GeocodeConfidence,
  JobSource,
  SalaryPeriod,
  WorkMode,
} from "./enums";

// ------------------------------------------------------------------- map

export type CompanyPin = {
  kind: "company";
  company_slug: string;
  name: string;
  logo_url: string | null;
  location_id: number;
  label: string;
  lat: number;
  lng: number;
  open_jobs: number;
  top_domains: Domain[];
  /** `city` means a jittered tech-hub centroid — badge it as approximate. */
  geocode_confidence: GeocodeConfidence;
};

export type AreaPin = {
  kind: "state" | "city";
  name: string;
  lat: number;
  lng: number;
  companies: number;
  jobs: number;
};

export type ClusterPin = {
  kind: "cluster";
  lat: number;
  lng: number;
  companies: number;
  jobs: number;
};

export type MapPin = CompanyPin | AreaPin | ClusterPin;

export type MapPinsResponse = {
  level: "state" | "city" | "company" | "cluster";
  clustered: boolean;
  total_companies: number;
  total_jobs: number;
  pins: MapPin[];
};

export function isCompanyPin(pin: MapPin): pin is CompanyPin {
  return pin.kind === "company";
}

export function isClusterPin(pin: MapPin): pin is ClusterPin {
  return pin.kind === "cluster";
}

export function isAreaPin(pin: MapPin): pin is AreaPin {
  return pin.kind === "state" || pin.kind === "city";
}

// --------------------------------------------------------------- company

export type JobSummary = {
  id: number;
  title: string;
  domain: Domain;
  sub_domain: string | null;
  work_mode: WorkMode | null;
  employment_type: EmploymentType | null;
  experience_min_years: number | null;
  experience_max_years: number | null;
  salary_min: string | null;
  salary_max: string | null;
  salary_currency: string | null;
  salary_period: SalaryPeriod | null;
  posted_at: string | null;
  location_label: string | null;
  /** Always our redirect. Never link `apply_url` directly. */
  apply_path: string;
};

export type DomainGroup = {
  domain: Domain;
  count: number;
  jobs: JobSummary[];
};

export type CompanyLocationSummary = {
  id: number;
  label: string;
  city: string | null;
  state: string | null;
  lat: number;
  lng: number;
  geocode_confidence: GeocodeConfidence;
  open_jobs: number;
};

export type CompanyDetail = {
  slug: string;
  name: string;
  website: string | null;
  careers_url: string | null;
  logo_url: string | null;
  industry: string | null;
  size_bucket: CompanySizeBucket | null;
  linkedin_url: string | null;
  total_open_jobs: number;
  locations: CompanyLocationSummary[];
  selected_location: CompanyLocationSummary | null;
  groups: DomainGroup[];
  remote_jobs: JobSummary[];
};

// ------------------------------------------------------------------- job

export type CompanySummary = {
  slug: string;
  name: string;
  logo_url: string | null;
  industry: string | null;
  size_bucket: CompanySizeBucket | null;
};

export type JobDetail = {
  id: number;
  title: string;
  domain: Domain;
  sub_domain: string | null;
  description_snippet: string | null;
  work_mode: WorkMode | null;
  employment_type: EmploymentType | null;
  experience_min_years: number | null;
  experience_max_years: number | null;
  salary_min: string | null;
  salary_max: string | null;
  salary_currency: string | null;
  salary_period: SalaryPeriod | null;
  posted_at: string | null;
  canonical_source: JobSource;
  apply_path: string;
  company: CompanySummary;
  location: CompanyLocationSummary | null;
};

// ------------------------------------------------------------------ meta

export type DomainFacet = { domain: Domain; label: string; count: number };

export type CityFacet = {
  city: string;
  state: string | null;
  lat: number;
  lng: number;
  companies: number;
  jobs: number;
};

export type FiltersMeta = {
  domains: DomainFacet[];
  cities: CityFacet[];
  work_modes: Record<string, number>;
  total_jobs: number;
  total_companies: number;
  default_posted_within_days: number;
};

export type PlaceSuggestion = {
  name: string;
  kind: "city" | "locality";
  city: string | null;
  state: string | null;
  lat: number;
  lng: number;
  zoom: number;
  open_jobs: number;
};

/** A job title the search box can offer, with how many openings match.
 *
 * Unlike a place, picking one filters the map instead of moving the camera --
 * the count is what the filter yields nationwide, not what is in view. */
export type RoleSuggestion = {
  title: string;
  open_jobs: number;
  domain: Domain | null;
};

// --------------------------------------------------------------- filters

export const EXPERIENCE_BANDS = ["0-2", "2-5", "5-8", "8-12", "12+"] as const;
export type ExperienceBand = (typeof EXPERIENCE_BANDS)[number];

export type JobFilterState = {
  domain: Domain[];
  workMode: WorkMode[];
  experienceBand: ExperienceBand | null;
  postedWithinDays: number | null;
  hasSalary: boolean;
  q: string;
};

export const EMPTY_FILTERS: JobFilterState = {
  domain: [],
  workMode: [],
  experienceBand: null,
  postedWithinDays: null,
  hasSalary: false,
  q: "",
};
