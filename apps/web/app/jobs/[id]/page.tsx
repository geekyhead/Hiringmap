import Link from "next/link";
import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { DOMAIN_LABELS, type JobDetail } from "@hiringmap/shared-types";
import { absoluteApplyUrl, getJob } from "@/lib/server-api";
import { initials, monogramColor, relativeDate, workModeLabel } from "@/lib/format";

type Props = { params: Promise<{ id: string }> };

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { id } = await params;
  const job = await getJob(Number(id));
  if (!job) return { title: "Job not found" };

  const where = job.location?.city ?? (job.work_mode === "remote" ? "Remote" : "India");
  return {
    title: `${job.title} at ${job.company.name} — ${where}`,
    description:
      job.description_snippet ??
      `${job.title} at ${job.company.name} in ${where}. Apply at the source.`,
    alternates: { canonical: `/jobs/${job.id}` },
  };
}

/**
 * Our own JobPosting markup.
 *
 * Describes our page, and `hiringOrganization` is the real employer — we are
 * the discovery layer, not the hirer. `directApply` is false because applying
 * always happens on the source site.
 */
function jobPostingJsonLd(job: JobDetail) {
  return {
    "@context": "https://schema.org",
    "@type": "JobPosting",
    title: job.title,
    description: job.description_snippet ?? job.title,
    datePosted: job.posted_at ?? undefined,
    employmentType: job.employment_type?.toUpperCase(),
    directApply: false,
    hiringOrganization: {
      "@type": "Organization",
      name: job.company.name,
      sameAs: `/company/${job.company.slug}`,
    },
    jobLocationType: job.work_mode === "remote" ? "TELECOMMUTE" : undefined,
    jobLocation: job.location
      ? {
          "@type": "Place",
          address: {
            "@type": "PostalAddress",
            addressLocality: job.location.city ?? undefined,
            addressRegion: job.location.state ?? undefined,
            addressCountry: "IN",
          },
        }
      : undefined,
    baseSalary:
      job.salary_min || job.salary_max
        ? {
            "@type": "MonetaryAmount",
            currency: job.salary_currency ?? "INR",
            value: {
              "@type": "QuantitativeValue",
              minValue: job.salary_min ? Number(job.salary_min) : undefined,
              maxValue: job.salary_max ? Number(job.salary_max) : undefined,
              unitText: (job.salary_period ?? "year").toUpperCase(),
            },
          }
        : undefined,
  };
}

export default async function JobPage({ params }: Props) {
  const { id } = await params;
  const job = await getJob(Number(id));
  if (!job) notFound();

  const facts: [string, string][] = [
    ["Company", job.company.name],
    ["Domain", DOMAIN_LABELS[job.domain]],
    ["Location", job.location?.label ?? (job.work_mode === "remote" ? "Remote" : "—")],
    ["Work mode", workModeLabel(job.work_mode) ?? "—"],
    ["Posted", relativeDate(job.posted_at)],
  ];

  return (
    <main className="mx-auto max-w-2xl px-6 py-10">
      <script
        type="application/ld+json"
        // Our own structured data, generated from our own fields.
        dangerouslySetInnerHTML={{ __html: JSON.stringify(jobPostingJsonLd(job)) }}
      />

      <Link
        href={`/company/${job.company.slug}`}
        className="text-muted-foreground text-sm hover:underline"
      >
        ← All roles at {job.company.name}
      </Link>

      <header className="mt-6 flex items-start gap-4">
        <div
          className="grid size-12 shrink-0 place-items-center rounded-xl text-base font-semibold text-white"
          style={{ backgroundColor: monogramColor(job.company.slug) }}
          aria-hidden
        >
          {initials(job.company.name)}
        </div>
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-balance">{job.title}</h1>
          <p className="text-muted-foreground text-sm">{job.company.name}</p>
        </div>
      </header>

      <dl className="border-border mt-6 divide-y rounded-lg border text-sm">
        {facts.map(([label, value]) => (
          <div key={label} className="flex justify-between gap-4 px-4 py-2.5">
            <dt className="text-muted-foreground">{label}</dt>
            <dd className="text-right">{value}</dd>
          </div>
        ))}
      </dl>

      {job.description_snippet && (
        <section className="mt-6">
          <h2 className="text-sm font-semibold">About the role</h2>
          <p className="text-muted-foreground mt-2 text-sm leading-relaxed">
            {job.description_snippet}
          </p>
          {/* We keep an excerpt only. The full description belongs to the
              source, and this page exists to send people there. */}
          <p className="text-muted-foreground mt-2 text-xs">
            Excerpt only — the full description is on the source posting.
          </p>
        </section>
      )}

      <a
        href={absoluteApplyUrl(job.apply_path)}
        target="_blank"
        rel="noopener noreferrer"
        className="bg-primary text-primary-foreground mt-8 block rounded-lg px-4 py-3 text-center text-sm font-medium"
      >
        Apply on {job.company.name}&rsquo;s site
      </a>
      <p className="text-muted-foreground mt-2 text-center text-xs">
        Opens the original posting. We never take applications.
      </p>
    </main>
  );
}
