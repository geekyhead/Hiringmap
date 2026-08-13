import Link from "next/link";
import type { Metadata } from "next";

import { DOMAIN_LABELS, JOB_DOMAINS } from "@hiringmap/shared-types";

export const metadata: Metadata = {
  title: "HiringMap — see who is hiring near you",
  description:
    "Open a map of India and see which companies are hiring in any area, grouped by domain. Every apply goes to the source.",
};

const CITIES: { name: string; lat: number; lng: number }[] = [
  { name: "Bengaluru", lat: 12.926, lng: 77.6762 },
  { name: "Hyderabad", lat: 17.4435, lng: 78.3772 },
  { name: "Pune", lat: 18.5913, lng: 73.7389 },
  { name: "Mumbai", lat: 19.0662, lng: 72.8688 },
  { name: "Gurugram", lat: 28.4949, lng: 77.0886 },
  { name: "Chennai", lat: 12.8996, lng: 80.2209 },
];

export default function HomePage() {
  return (
    <main className="mx-auto flex min-h-dvh max-w-3xl flex-col justify-center gap-10 px-6 py-16">
      <div className="space-y-4">
        <h1 className="text-4xl font-semibold tracking-tight text-balance sm:text-5xl">
          See who is hiring near you
        </h1>
        <p className="text-muted-foreground text-lg text-pretty">
          Zoom into any part of India and find the companies with open roles there. Click a pin,
          see the roles grouped by domain, and apply on the company&rsquo;s own site.
        </p>
        <div className="flex flex-wrap gap-3 pt-2">
          <Link
            href="/map"
            className="bg-primary text-primary-foreground rounded-lg px-5 py-2.5 text-sm font-medium"
          >
            Open the map
          </Link>
          <Link
            href="/map?mode=remote"
            className="border-border rounded-lg border px-5 py-2.5 text-sm font-medium"
          >
            Remote roles
          </Link>
        </div>
        {/* No sign-in wall: the map is the product, and gating it would kill
            both SEO and the top of the funnel. */}
        <p className="text-muted-foreground pt-1 text-xs">
          No account needed to browse.
        </p>
      </div>

      <section className="space-y-3">
        <h2 className="text-muted-foreground text-xs font-medium tracking-wide uppercase">
          Jump to a city
        </h2>
        <ul className="flex flex-wrap gap-2">
          {CITIES.map((city) => (
            <li key={city.name}>
              <Link
                href={`/map?lat=${city.lat}&lng=${city.lng}&z=11`}
                className="border-border bg-card hover:bg-muted block rounded-full border px-3.5 py-1.5 text-sm"
              >
                {city.name}
              </Link>
            </li>
          ))}
        </ul>
      </section>

      <section className="space-y-3">
        <h2 className="text-muted-foreground text-xs font-medium tracking-wide uppercase">
          Browse by domain
        </h2>
        <ul className="flex flex-wrap gap-2">
          {JOB_DOMAINS.map((domain) => (
            <li key={domain}>
              <Link
                href={`/map?domain=${domain}`}
                className="border-border bg-card hover:bg-muted block rounded-md border px-3 py-1 text-sm"
              >
                {DOMAIN_LABELS[domain]}
              </Link>
            </li>
          ))}
        </ul>
      </section>
    </main>
  );
}
