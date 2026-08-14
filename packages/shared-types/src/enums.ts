/**
 * Enum values shared with the backend.
 *
 * These mirror `apps/api/src/hiringmap/enums.py`. A backend test parses this
 * file and fails if the two drift, so add members in both places.
 *
 * Written as `as const` arrays rather than TypeScript enums: the arrays are
 * iterable at runtime (filter chips, dropdowns) and the derived union types
 * are exactly as strict.
 */

export const JOB_DOMAINS = [
  "engineering",
  "data_ai",
  "product",
  "design",
  "sales",
  "marketing",
  "finance",
  "hr",
  "operations",
  "legal",
  "support",
  "research",
  "other",
] as const;
export type Domain = (typeof JOB_DOMAINS)[number];

export const WORK_MODES = ["onsite", "hybrid", "remote"] as const;
export type WorkMode = (typeof WORK_MODES)[number];

export const JOB_STATUSES = ["active", "expired", "dead_link"] as const;
export type JobStatus = (typeof JOB_STATUSES)[number];

export const JOB_SOURCES = [
  "company_careers",
  "greenhouse",
  "lever",
  "ashby",
  "workable",
  "smartrecruiters",
  "recruitee",
  "teamtailor",
  "personio",
  "workday",
  "darwinbox",
  "keka",
  "zoho_recruit",
  "freshteam",
  "jsonld_careers",
  "jsearch",
  "adzuna",
  "jooble",
  "careerjet",
  "naukri_partner",
  "foundit_partner",
  "linkedin_partner",
  "seed",
] as const;
export type JobSource = (typeof JOB_SOURCES)[number];

export const GEOCODE_CONFIDENCES = ["exact", "locality", "city"] as const;
export type GeocodeConfidence = (typeof GEOCODE_CONFIDENCES)[number];

export const COMPANY_SIZE_BUCKETS = [
  "1-10",
  "11-50",
  "51-200",
  "201-500",
  "501-1000",
  "1001-5000",
  "5001-10000",
  "10001+",
] as const;
export type CompanySizeBucket = (typeof COMPANY_SIZE_BUCKETS)[number];

export const EMPLOYMENT_TYPES = [
  "full_time",
  "part_time",
  "contract",
  "internship",
  "temporary",
  "other",
] as const;
export type EmploymentType = (typeof EMPLOYMENT_TYPES)[number];

export const SALARY_PERIODS = ["hour", "day", "week", "month", "year"] as const;
export type SalaryPeriod = (typeof SALARY_PERIODS)[number];

export const CRAWL_STATUSES = ["running", "success", "partial", "failed"] as const;
export type CrawlStatus = (typeof CRAWL_STATUSES)[number];

export const CLASSIFICATION_METHODS = ["rule", "llm", "manual"] as const;
export type ClassificationMethod = (typeof CLASSIFICATION_METHODS)[number];

/** Human labels for the domain filter chips. */
export const DOMAIN_LABELS: Record<Domain, string> = {
  engineering: "Engineering",
  data_ai: "Data & AI",
  product: "Product",
  design: "Design",
  sales: "Sales",
  marketing: "Marketing",
  finance: "Finance",
  hr: "HR",
  operations: "Operations",
  legal: "Legal",
  support: "Support",
  research: "Research",
  other: "Other",
};
