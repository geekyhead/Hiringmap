import Link from "next/link";
import type { Metadata, Route } from "next";
import { notFound } from "next/navigation";

import { DOMAIN_LABELS } from "@hiringmap/shared-types";
import { absoluteApplyUrl, getCompany } from "@/lib/server-api";
import { experienceLabel, initials, monogramColor, relativeDate, salaryLabel, workModeLabel } from "@/lib/format";

type Props = { params: Promise<{ slug: string }> };

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { slug } = await params;
  const company = await getCompany(slug);
  if (!company) return { title: "Company not found" };

  const cities = company.locations.map((location) => location.city).filter(Boolean);
  const where = [...new Set(cities)].slice(0, 3).join(", ");
  return {
    title: `${company.name} jobs${where ? ` in ${where}` : ""}`,
    description: `${company.total_open_jobs} open roles at ${company.name}${
      where ? ` across ${where}` : ""
    }. See them on the map and apply at the source.`,
    alternates: { canonical: `/company/${company.slug}` },
  };
}

export default async function CompanyPage({ params }: Props) {
  const { slug } = await params;
  const company = await getCompany(slug);
  if (!company) notFound();

  // typedRoutes cannot verify a computed href, so it is asserted once here
  // rather than at the call site.
  const mapHref = (company.locations[0]
    ? `/map?lat=${company.locations[0].lat}&lng=${company.locations[0].lng}&z=13&company=${company.slug}&loc=${company.locations[0].id}`
    : "/map") as Route;

  return (
    <main className="mx-auto max-w-3xl px-6 py-10">
      <Link href="/map" className="text-muted-foreground text-sm hover:underline">
        ← Back to the map
      </Link>

      <header className="mt-6 flex items-start gap-4">
        <div
          className="grid size-14 shrink-0 place-items-center rounded-xl text-lg font-semibold text-white"
          style={{ backgroundColor: monogramColor(company.slug) }}
          aria-hidden
        >
          {initials(company.name)}
        </div>
        <div className="min-w-0">
          <h1 className="text-2xl font-semibold tracking-tight">{company.name}</h1>
          <p className="text-muted-foreground text-sm">
            {[company.industry, company.size_bucket && `${company.size_bucket} people`]
              .filter(Boolean)
              .join(" · ")}
          </p>
          <p className="mt-2 text-sm">
            <strong>{company.total_open_jobs}</strong> open roles ·{" "}
            <Link href={mapHref} className="underline">
              view on map
            </Link>
          </p>
        </div>
      </header>

      {company.locations.length > 0 && (
        <section className="mt-8">
          <h2 className="text-muted-foreground text-xs font-medium tracking-wide uppercase">
            Offices
          </h2>
          <ul className="mt-2 flex flex-wrap gap-2">
            {company.locations.map((location) => (
              <li
                key={location.id}
                className="border-border bg-card rounded-full border px-3 py-1 text-sm"
              >
                {location.label}
                <span className="text-muted-foreground ml-1.5 text-xs">{location.open_jobs}</span>
                {location.geocode_confidence === "city" && (
                  <span className="text-muted-foreground ml-1 text-[10px]" title="Approximate location">
                    ~
                  </span>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}

      {company.groups.map((group) => (
        <section key={group.domain} className="mt-8">
          <h2 className="text-sm font-semibold">
            {DOMAIN_LABELS[group.domain]}
            <span className="text-muted-foreground ml-2 text-xs font-normal">{group.count}</span>
          </h2>
          <ul className="border-border mt-2 divide-y rounded-lg border">
            {group.jobs.map((job) => {
              const facts = [
                workModeLabel(job.work_mode),
                experienceLabel(job),
                salaryLabel(job),
                job.location_label,
                relativeDate(job.posted_at),
              ].filter(Boolean);
              return (
                <li key={job.id} className="flex items-start justify-between gap-4 p-3">
                  <div className="min-w-0">
                    <Link href={`/jobs/${job.id}`} className="text-sm font-medium hover:underline">
                      {job.title}
                    </Link>
                    <p className="text-muted-foreground mt-1 text-xs">{facts.join(" · ")}</p>
                  </div>
                  <a
                    href={absoluteApplyUrl(job.apply_path)}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="bg-primary text-primary-foreground shrink-0 rounded-md px-3 py-1.5 text-xs font-medium"
                  >
                    Apply
                  </a>
                </li>
              );
            })}
          </ul>
        </section>
      ))}

      {company.total_open_jobs === 0 && (
        <p className="text-muted-foreground mt-8 text-sm">
          No open roles right now. They come and go — check back.
        </p>
      )}
    </main>
  );
}
