"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import {
  DOMAIN_LABELS,
  type CompanyDetail,
  type JobFilterState,
  type JobSummary,
} from "@hiringmap/shared-types";
import { applyUrl, fetchCompany } from "@/lib/api";
import { experienceLabel, initials, monogramColor, relativeDate, salaryLabel, workModeLabel } from "@/lib/format";
import { cn } from "@/lib/utils";

type Props = {
  slug: string;
  locationId: number | null;
  filters: Partial<JobFilterState>;
  onClose: () => void;
};

export function CompanyDrawer({ slug, locationId, filters, onClose }: Props) {
  const [company, setCompany] = useState<CompanyDetail | null>(null);
  // Starts true: the component is keyed per selection, so a mount always
  // means a fetch is about to run.
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [openDomains, setOpenDomains] = useState<Set<string>>(new Set());

  useEffect(() => {
    const controller = new AbortController();
    // No synchronous setState here. On a filter change the previous roles stay
    // visible until the new ones arrive, which reads better than a skeleton
    // flashing on every chip toggle.
    fetchCompany(slug, locationId, filters, controller.signal)
      .then((detail) => {
        if (controller.signal.aborted) return;
        setError(null);
        setCompany(detail);
        // Open the biggest group by default: one click to the roles that
        // matter, rather than an accordion wall.
        setOpenDomains(new Set(detail.groups.slice(0, 1).map((group) => group.domain)));
      })
      .catch((caught: Error) => {
        if (controller.signal.aborted || caught.name === "AbortError") return;
        setError("Could not load this company.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [slug, locationId, JSON.stringify(filters)]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const toggle = (domain: string) => {
    setOpenDomains((current) => {
      const next = new Set(current);
      if (next.has(domain)) next.delete(domain);
      else next.add(domain);
      return next;
    });
  };

  return (
    <aside
      className={cn(
        "bg-card border-border pointer-events-auto flex flex-col border shadow-xl",
        // Bottom sheet on mobile, right rail on desktop.
        "fixed inset-x-0 bottom-0 z-30 max-h-[75dvh] rounded-t-2xl",
        "sm:top-0 sm:right-0 sm:bottom-0 sm:left-auto sm:max-h-none sm:w-[26rem] sm:rounded-none sm:border-y-0 sm:border-r-0",
      )}
      aria-label="Company details"
    >
      <header className="border-border flex items-start gap-3 border-b p-4">
        {company ? (
          <div
            className="grid size-11 shrink-0 place-items-center rounded-lg text-sm font-semibold text-white"
            style={{ backgroundColor: monogramColor(company.slug) }}
            aria-hidden
          >
            {initials(company.name)}
          </div>
        ) : (
          <div className="bg-muted size-11 shrink-0 animate-pulse rounded-lg" />
        )}

        <div className="min-w-0 flex-1">
          <h2 className="truncate text-base font-semibold">{company?.name ?? "Loading…"}</h2>
          <p className="text-muted-foreground truncate text-xs">
            {[company?.industry, company?.size_bucket && `${company.size_bucket} people`]
              .filter(Boolean)
              .join(" · ") || " "}
          </p>
          {company?.selected_location && (
            <p className="text-muted-foreground mt-1 flex items-center gap-1.5 text-xs">
              <span>{company.selected_location.label}</span>
              {company.selected_location.geocode_confidence === "city" && (
                <span
                  className="border-border rounded border px-1 py-px text-[10px]"
                  title="We could only resolve this to the city, so the pin is approximate."
                >
                  approx.
                </span>
              )}
            </p>
          )}
        </div>

        <button
          type="button"
          onClick={onClose}
          className="hover:bg-muted rounded p-1.5 text-lg leading-none"
          aria-label="Close"
        >
          ×
        </button>
      </header>

      <div className="flex-1 overflow-y-auto overscroll-contain">
        {loading && <SkeletonRoles />}
        {error && <p className="text-muted-foreground p-4 text-sm">{error}</p>}

        {company && !loading && (
          <>
            <p className="text-muted-foreground border-border border-b px-4 py-2 text-xs">
              {company.total_open_jobs} open{" "}
              {company.total_open_jobs === 1 ? "role" : "roles"}
              {company.locations.length > 1 && ` · ${company.locations.length} offices`}
            </p>

            {company.groups.length === 0 && (
              <p className="text-muted-foreground p-4 text-sm">
                No roles match the current filters.
              </p>
            )}

            {company.groups.map((group) => {
              const open = openDomains.has(group.domain);
              return (
                <section key={group.domain} className="border-border border-b">
                  <button
                    type="button"
                    onClick={() => toggle(group.domain)}
                    className="hover:bg-muted flex w-full items-center justify-between px-4 py-3 text-left"
                    aria-expanded={open}
                  >
                    <span className="text-sm font-medium">{DOMAIN_LABELS[group.domain]}</span>
                    <span className="text-muted-foreground flex items-center gap-2 text-xs">
                      {group.count}
                      <span aria-hidden>{open ? "−" : "+"}</span>
                    </span>
                  </button>
                  {open && (
                    <ul>
                      {group.jobs.map((job) => (
                        <JobRow key={job.id} job={job} />
                      ))}
                    </ul>
                  )}
                </section>
              );
            })}
          </>
        )}
      </div>

      {company?.careers_url && (
        <footer className="border-border border-t p-3">
          <a
            href={company.careers_url}
            target="_blank"
            rel="noopener noreferrer nofollow"
            className="text-muted-foreground hover:text-foreground block text-center text-xs underline"
          >
            All roles on {company.name}&rsquo;s careers page
          </a>
        </footer>
      )}
    </aside>
  );
}

function JobRow({ job }: { job: JobSummary }) {
  const facts = [
    workModeLabel(job.work_mode),
    experienceLabel(job),
    salaryLabel(job),
    job.location_label,
  ].filter(Boolean);

  return (
    <li className="border-border hover:bg-muted/60 border-t px-4 py-3">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <Link
            href={`/jobs/${job.id}`}
            className="block text-sm leading-snug font-medium hover:underline"
          >
            {job.title}
          </Link>
          <p className="text-muted-foreground mt-1 text-xs">{facts.join(" · ")}</p>
          <p className="text-muted-foreground mt-0.5 text-[11px]">
            {relativeDate(job.posted_at)}
          </p>
        </div>
        {/* Routed through our redirect, never straight to apply_url: that is
            what gives click data and lets a dead link be repaired. */}
        <a
          href={applyUrl(job.apply_path)}
          target="_blank"
          rel="noopener noreferrer"
          className="bg-primary text-primary-foreground shrink-0 rounded-md px-3 py-1.5 text-xs font-medium hover:opacity-90"
        >
          Apply
        </a>
      </div>
    </li>
  );
}

function SkeletonRoles() {
  return (
    <div className="space-y-3 p-4">
      {[0, 1, 2, 3].map((index) => (
        <div key={index} className="bg-muted h-12 animate-pulse rounded" />
      ))}
    </div>
  );
}

export default CompanyDrawer;
