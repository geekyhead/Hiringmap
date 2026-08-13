import { JOB_DOMAINS, DOMAIN_LABELS } from "@hiringmap/shared-types";

/**
 * Placeholder landing page. The real one lands in Phase 2 alongside /map.
 * It exists now so the build, the Tailwind pipeline and the shared-types
 * workspace link are all exercised by CI from day one.
 */
export default function HomePage() {
  return (
    <main className="mx-auto flex min-h-dvh max-w-3xl flex-col justify-center gap-8 px-6 py-16">
      <div className="space-y-3">
        <p className="text-muted-foreground text-sm font-medium tracking-wide uppercase">
          Phase 0 · scaffold
        </p>
        <h1 className="text-4xl font-semibold tracking-tight text-balance">
          Map-first job discovery for India
        </h1>
        <p className="text-muted-foreground text-lg text-pretty">
          Zoom into an area, see which companies are hiring there, and go straight to the source to
          apply.
        </p>
      </div>

      <div className="space-y-3">
        <h2 className="text-muted-foreground text-sm font-medium">Domains we classify into</h2>
        <ul className="flex flex-wrap gap-2">
          {JOB_DOMAINS.map((domain) => (
            <li
              key={domain}
              className="border-border bg-card rounded-md border px-3 py-1 text-sm"
            >
              {DOMAIN_LABELS[domain]}
            </li>
          ))}
        </ul>
      </div>
    </main>
  );
}
