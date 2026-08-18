"use client";

import Link from "next/link";
import dynamic from "next/dynamic";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type {
  Domain,
  ExperienceBand,
  FiltersMeta,
  JobFilterState,
  MapPinsResponse,
  PlaceSuggestion,
  WorkMode,
} from "@hiringmap/shared-types";
import { fetchFiltersMeta } from "@/lib/api";
import { INDIA_CENTER, INDIA_ZOOM, usingFallbackTiles } from "@/lib/mapStyle";

import { CompanyDrawer } from "@/components/map/CompanyDrawer";
import { FilterBar, SearchBox } from "@/components/map/MapControls";
import type { Camera } from "@/components/map/MapView";

// MapLibre touches `window` at import time, so it cannot be server-rendered.
const MapView = dynamic(() => import("@/components/map/MapView"), {
  ssr: false,
  loading: () => <div className="bg-muted h-full w-full animate-pulse" />,
});

/**
 * URL is the single source of truth for camera, filters and selection, so
 * every view is shareable and the back button does what it should.
 */
function readState(params: URLSearchParams): {
  camera: Camera;
  filters: JobFilterState;
  company: string | null;
  locationId: number | null;
} {
  const number = (key: string, fallback: number): number => {
    const parsed = Number(params.get(key));
    return Number.isFinite(parsed) && params.get(key) !== null ? parsed : fallback;
  };
  const postedRaw = params.get("posted");
  return {
    camera: {
      lat: number("lat", INDIA_CENTER[1]),
      lng: number("lng", INDIA_CENTER[0]),
      zoom: number("z", INDIA_ZOOM),
    },
    filters: {
      domain: params.getAll("domain") as Domain[],
      workMode: params.getAll("mode") as WorkMode[],
      experienceBand: (params.get("exp") as ExperienceBand | null) ?? null,
      postedWithinDays: postedRaw === null ? null : Number(postedRaw),
      hasSalary: params.get("salary") === "1",
      q: params.get("q") ?? "",
    },
    company: params.get("company"),
    locationId: params.get("loc") ? Number(params.get("loc")) : null,
  };
}

function writeState(
  camera: Camera,
  filters: JobFilterState,
  company: string | null,
  locationId: number | null,
): string {
  const params = new URLSearchParams();
  params.set("lat", camera.lat.toFixed(4));
  params.set("lng", camera.lng.toFixed(4));
  params.set("z", camera.zoom.toFixed(1));
  for (const domain of filters.domain) params.append("domain", domain);
  for (const mode of filters.workMode) params.append("mode", mode);
  if (filters.experienceBand) params.set("exp", filters.experienceBand);
  if (filters.postedWithinDays != null) params.set("posted", String(filters.postedWithinDays));
  if (filters.hasSalary) params.set("salary", "1");
  if (filters.q) params.set("q", filters.q);
  if (company) params.set("company", company);
  if (locationId != null) params.set("loc", String(locationId));
  return params.toString();
}

export function MapPage() {
  const searchParams = useSearchParams();
  const initial = useMemo(
    () => readState(new URLSearchParams(searchParams.toString())),
    // Read once on mount: after that this component owns the state and pushes
    // it to the URL, and re-reading would fight the map's own camera updates.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );

  const [camera, setCamera] = useState<Camera>(initial.camera);
  const [filters, setFilters] = useState<JobFilterState>(initial.filters);
  const [company, setCompany] = useState<string | null>(initial.company);
  const [locationId, setLocationId] = useState<number | null>(initial.locationId);
  const [meta, setMeta] = useState<FiltersMeta | null>(null);
  const [result, setResult] = useState<MapPinsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [flyTo, setFlyTo] = useState<{
    lat: number;
    lng: number;
    zoom: number;
    nonce: number;
  } | null>(null);
  const nonce = useRef(0);

  useEffect(() => {
    const controller = new AbortController();
    fetchFiltersMeta(controller.signal)
      .then(setMeta)
      .catch(() => undefined);
    return () => controller.abort();
  }, []);

  // Mirror state into the URL without adding a history entry per pan.
  useEffect(() => {
    const query = writeState(camera, filters, company, locationId);
    window.history.replaceState(null, "", `/map?${query}`);
  }, [camera, filters, company, locationId]);

  const apiFilters = useMemo(
    () => ({
      domain: filters.domain,
      workMode: filters.workMode,
      experienceBand: filters.experienceBand,
      postedWithinDays: filters.postedWithinDays,
      hasSalary: filters.hasSalary,
      q: filters.q,
    }),
    [filters],
  );

  const onSelectCompany = useCallback((slug: string, location: number) => {
    setCompany(slug);
    setLocationId(location || null);
  }, []);

  const onResult = useCallback((response: MapPinsResponse | null, isLoading: boolean) => {
    setLoading(isLoading);
    if (response) setResult(response);
  }, []);

  const pickRole = (title: string) => {
    // Filters rather than flying: a role is not a location, and the candidate
    // usually wants to see where it exists before moving anywhere.
    setFilters((current) => ({ ...current, q: title }));
  };

  const pickPlace = (place: PlaceSuggestion) => {
    nonce.current += 1;
    setFlyTo({ lat: place.lat, lng: place.lng, zoom: place.zoom, nonce: nonce.current });
  };

  const nearMe = () => {
    if (!("geolocation" in navigator)) return;
    navigator.geolocation.getCurrentPosition(
      (position) => {
        nonce.current += 1;
        setFlyTo({
          lat: position.coords.latitude,
          lng: position.coords.longitude,
          zoom: 12,
          nonce: nonce.current,
        });
      },
      () => undefined,
      { timeout: 8000 },
    );
  };

  return (
    <div className="relative h-dvh w-full overflow-hidden">
      <div className="absolute inset-0">
        <MapView
          camera={camera}
          filters={apiFilters}
          onCameraChange={setCamera}
          onSelectCompany={onSelectCompany}
          onResult={onResult}
          flyTo={flyTo}
        />
      </div>

      <div className="pointer-events-none absolute inset-x-0 top-0 z-20 p-3">
        <div className="pointer-events-auto mx-auto flex max-w-5xl flex-col gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <Link
              href="/"
              className="bg-card border-border rounded-lg border px-3 py-2 text-sm font-semibold shadow-sm"
            >
              HiringMap
            </Link>
            <SearchBox
              onPick={pickPlace}
              onPickRole={pickRole}
              onNearMe={nearMe}
              activeRole={filters.q}
            />
            <StatusPill loading={loading} result={result} />
          </div>
          <div className="bg-card/95 border-border rounded-xl border p-2 shadow-sm backdrop-blur">
            <FilterBar
              filters={filters}
              meta={meta}
              onChange={(next) => setFilters((current) => ({ ...current, ...next }))}
            />
          </div>
          {usingFallbackTiles() && (
            <p className="text-muted-foreground bg-card/90 w-fit rounded px-2 py-1 text-[11px]">
              Development basemap. Set NEXT_PUBLIC_MAPTILER_KEY before launch.
            </p>
          )}
        </div>
      </div>

      {company && (
        // Keyed by selection so opening a different company starts from a
        // clean slate instead of flashing the previous one's roles.
        <CompanyDrawer
          key={`${company}:${locationId ?? "all"}`}
          slug={company}
          locationId={locationId}
          filters={apiFilters}
          onClose={() => {
            setCompany(null);
            setLocationId(null);
          }}
        />
      )}
    </div>
  );
}

function StatusPill({
  loading,
  result,
}: {
  loading: boolean;
  result: MapPinsResponse | null;
}) {
  let text = "Loading…";
  if (!loading && result) {
    const noun = result.level === "state" ? "states" : result.level === "city" ? "cities" : "companies";
    text = result.clustered
      ? `${result.total_jobs} jobs · zoom in to see companies`
      : `${result.total_jobs} jobs · ${result.pins.length} ${noun}`;
  }
  if (!loading && !result) text = "No results";

  return (
    <span className="bg-card border-border text-muted-foreground rounded-lg border px-3 py-2 text-xs shadow-sm">
      {text}
    </span>
  );
}

export default MapPage;
