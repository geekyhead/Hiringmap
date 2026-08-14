import type { Feature, FeatureCollection, Point } from "geojson";
import type { GeoJSONSource, Map as MapLibreMap } from "maplibre-gl";

import type { MapPin, MapPinsResponse } from "@hiringmap/shared-types";
import { monogramColor } from "@/lib/format";

export const PIN_SOURCE = "hiringmap-pins";
export const COMPANY_CIRCLE_LAYER = "pins-company-circle";
export const COMPANY_COUNT_LAYER = "pins-company-count";
export const COMPANY_NAME_LAYER = "pins-company-name";
export const AREA_CIRCLE_LAYER = "pins-area-circle";
export const AREA_LABEL_LAYER = "pins-area-label";

type PinProperties = {
  kind: MapPin["kind"];
  slug: string;
  name: string;
  jobs: number;
  companies: number;
  locationId: number;
  color: string;
  approximate: boolean;
};

export type PinFeature = Feature<Point, PinProperties>;

/**
 * Pins as GeoJSON for MapLibre's own layers.
 *
 * Deliberately not DOM markers: at a few hundred pins those stop being
 * scrollable at 60fps, and the brief calls for thousands. Everything here is
 * drawn on the GPU from one source.
 */
export function pinsToGeoJson(
  response: MapPinsResponse,
): FeatureCollection<Point, PinProperties> {
  return {
    type: "FeatureCollection",
    features: response.pins.map((pin): PinFeature => {
      const isCompany = pin.kind === "company";
      const name = isCompany ? pin.name : pin.kind === "cluster" ? "" : pin.name;
      const slug = isCompany ? pin.company_slug : "";
      return {
        type: "Feature",
        geometry: { type: "Point", coordinates: [pin.lng, pin.lat] },
        properties: {
          kind: pin.kind,
          slug,
          name,
          jobs: isCompany ? pin.open_jobs : pin.jobs,
          companies: isCompany ? 1 : pin.companies,
          locationId: isCompany ? pin.location_id : 0,
          color: isCompany ? monogramColor(pin.company_slug) : "#0f766e",
          approximate: isCompany ? pin.geocode_confidence === "city" : false,
        },
      };
    }),
  };
}

/** Centre-to-centre pixel gap between two company pins.
 *
 * A company circle is at most 20px in radius, so 46px clears both discs and
 * leaves room for the name underneath. Below this, MapLibre's label collision
 * suppresses one of the two names and that pin becomes unreadable -- you can
 * see a dot but not who it is.
 */
const MIN_PIN_GAP_PX = 46;

type Projected = { feature: PinFeature; x: number; y: number };

/** Passes of the push-apart below. Each pass fixes the worst overlaps and can
 * create milder new ones as pins move into their neighbours; in practice a
 * crowd of a few hundred settles well inside this budget. */
const RELAX_PASSES = 24;

/** How far a pin may be displaced from where it really is, in pixels.
 *
 * Without a ceiling a dense city could march a pin most of the way across the
 * screen and the map would start lying about where the office is. These pins
 * are already badged approximate; this keeps the fib small. */
const MAX_DISPLACEMENT_PX = 3 * 46;

/** A stable direction to shove two exactly-coincident pins apart in.
 *
 * Two pins on the identical pixel have no axis to separate along, so one is
 * derived from the slug. Hash rather than index: it must not change when the
 * API returns the same crowd in a different order. */
function nudgeAngle(slug: string): number {
  let hash = 0;
  for (let index = 0; index < slug.length; index += 1) {
    hash = (hash * 31 + slug.charCodeAt(index)) | 0;
  }
  return ((hash >>> 0) % 3600) * (Math.PI / 1800);
}

/**
 * Push company pins apart until each has room for its own label.
 *
 * Two employers at one address is a real thing -- a tech park, a shared
 * building -- and no amount of geographic jitter fixes it, because "too close
 * to read" is a pixel distance, not a metric one. So the spread is computed in
 * screen space at the current zoom, and recomputed on every data load: zoom in
 * and the crowd relaxes back towards where the offices actually are.
 *
 * Relaxation rather than arranging each pile in a ring. A ring fixes one pile
 * in isolation and then quietly pushes its members into the pile next door --
 * measured on Hyderabad at zoom 15, ring layout still left nine pairs closer
 * than 40px. Nudging every overlapping pair apart a little, repeatedly, settles
 * the whole neighbourhood at once.
 *
 * Deterministic throughout: pins are processed in slug order and coincident
 * pins separate along a hash-derived axis, so the same crowd resolves the same
 * way whatever order the API returned it in.
 */
export function separateOverlappingPins(
  collection: FeatureCollection<Point, PinProperties>,
  map: MapLibreMap,
): FeatureCollection<Point, PinProperties> {
  const pins: Projected[] = [];
  for (const feature of collection.features) {
    // Clusters and rollups are already grid-spaced by the API, and nudging an
    // aggregate would misplace the whole area it stands for.
    if (feature.properties.kind !== "company") continue;
    const [lng, lat] = feature.geometry.coordinates as [number, number];
    const point = map.project([lng, lat]);
    pins.push({ feature, x: point.x, y: point.y });
  }
  if (pins.length < 2) return collection;

  pins.sort((a, b) => a.feature.properties.slug.localeCompare(b.feature.properties.slug));
  const origin = pins.map((pin) => ({ x: pin.x, y: pin.y }));

  // Seed exactly-coincident pins onto a ring before relaxing. Pins stacked on
  // one pixel have no gradient to separate along, so the push-apart below
  // crawls; giving the pile a shape first lets relaxation do the part it is
  // actually good at, which is resolving collisions *between* piles.
  const stacks = new Map<string, Projected[]>();
  for (const pin of pins) {
    const key = `${Math.round(pin.x)}:${Math.round(pin.y)}`;
    const stack = stacks.get(key);
    if (stack) stack.push(pin);
    else stacks.set(key, [pin]);
  }
  for (const stack of stacks.values()) {
    if (stack.length < 2) continue;
    const radius = (MIN_PIN_GAP_PX * stack.length) / (2 * Math.PI) + MIN_PIN_GAP_PX / 2;
    stack.forEach((pin, index) => {
      const angle = (2 * Math.PI * index) / stack.length;
      pin.x += radius * Math.cos(angle);
      pin.y += radius * Math.sin(angle);
    });
  }

  for (let pass = 0; pass < RELAX_PASSES; pass += 1) {
    let collided = false;
    for (let i = 0; i < pins.length; i += 1) {
      for (let j = i + 1; j < pins.length; j += 1) {
        const a = pins[i]!;
        const b = pins[j]!;
        let dx = b.x - a.x;
        let dy = b.y - a.y;
        let distance = Math.hypot(dx, dy);
        if (distance >= MIN_PIN_GAP_PX) continue;
        collided = true;
        if (distance < 1e-6) {
          const angle = nudgeAngle(b.feature.properties.slug);
          dx = Math.cos(angle);
          dy = Math.sin(angle);
          distance = 1;
        }
        const push = (MIN_PIN_GAP_PX - distance) / 2 + 0.5;
        const ux = (dx / distance) * push;
        const uy = (dy / distance) * push;
        a.x -= ux;
        a.y -= uy;
        b.x += ux;
        b.y += uy;
      }
    }
    if (!collided) break;
  }

  const moved = new Map<PinFeature, [number, number]>();
  pins.forEach((pin, index) => {
    const from = origin[index]!;
    let dx = pin.x - from.x;
    let dy = pin.y - from.y;
    const drift = Math.hypot(dx, dy);
    if (drift < 0.01) return;
    if (drift > MAX_DISPLACEMENT_PX) {
      dx = (dx / drift) * MAX_DISPLACEMENT_PX;
      dy = (dy / drift) * MAX_DISPLACEMENT_PX;
    }
    const { lng, lat } = map.unproject([from.x + dx, from.y + dy]);
    moved.set(pin.feature, [lng, lat]);
  });
  if (moved.size === 0) return collection;

  return {
    type: "FeatureCollection",
    features: collection.features.map((feature) => {
      const coordinates = moved.get(feature);
      if (!coordinates) return feature;
      return { ...feature, geometry: { type: "Point", coordinates } };
    }),
  };
}

export function setPinData(map: MapLibreMap, response: MapPinsResponse): void {
  const source = map.getSource(PIN_SOURCE) as GeoJSONSource | undefined;
  source?.setData(separateOverlappingPins(pinsToGeoJson(response), map));
}

/** Radius grows with the log of the job count, so one huge employer does not
 * produce a circle that swallows the city. */
const RADIUS_BY_JOBS: unknown = [
  "interpolate",
  ["linear"],
  ["log10", ["max", ["get", "jobs"], 1]],
  0,
  14,
  1,
  20,
  2,
  28,
  3,
  38,
];

export function installPinLayers(map: MapLibreMap): void {
  if (map.getSource(PIN_SOURCE)) return;

  map.addSource(PIN_SOURCE, {
    type: "geojson",
    data: { type: "FeatureCollection", features: [] },
  });

  // --- state and city rollups -------------------------------------------
  map.addLayer({
    id: AREA_CIRCLE_LAYER,
    type: "circle",
    source: PIN_SOURCE,
    filter: ["in", ["get", "kind"], ["literal", ["state", "city", "cluster"]]],
    paint: {
      "circle-radius": RADIUS_BY_JOBS as never,
      "circle-color": "#0f766e",
      "circle-opacity": 0.85,
      "circle-stroke-width": 2,
      "circle-stroke-color": "#ffffff",
    },
  });
  map.addLayer({
    id: AREA_LABEL_LAYER,
    type: "symbol",
    source: PIN_SOURCE,
    filter: ["in", ["get", "kind"], ["literal", ["state", "city", "cluster"]]],
    layout: {
      "text-field": ["to-string", ["get", "jobs"]],
      "text-size": 13,
      "text-font": ["Open Sans Bold", "Arial Unicode MS Bold"],
      "text-allow-overlap": true,
    },
    paint: { "text-color": "#ffffff" },
  });

  // --- individual company pins ------------------------------------------
  map.addLayer({
    id: COMPANY_CIRCLE_LAYER,
    type: "circle",
    source: PIN_SOURCE,
    filter: ["==", ["get", "kind"], "company"],
    paint: {
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 10, 12, 16, 20],
      "circle-color": ["get", "color"],
      "circle-opacity": 0.92,
      "circle-stroke-width": 2,
      // Dashed-looking ring is not available; an approximate pin gets a
      // lighter ring instead, and the drawer says so in words.
      "circle-stroke-color": ["case", ["get", "approximate"], "#cbd5e1", "#ffffff"],
    },
  });
  map.addLayer({
    id: COMPANY_COUNT_LAYER,
    type: "symbol",
    source: PIN_SOURCE,
    filter: ["==", ["get", "kind"], "company"],
    layout: {
      "text-field": ["to-string", ["get", "jobs"]],
      "text-size": 12,
      "text-font": ["Open Sans Bold", "Arial Unicode MS Bold"],
      "text-allow-overlap": true,
    },
    paint: { "text-color": "#ffffff" },
  });
  map.addLayer({
    id: COMPANY_NAME_LAYER,
    type: "symbol",
    source: PIN_SOURCE,
    minzoom: 12,
    filter: ["==", ["get", "kind"], "company"],
    layout: {
      "text-field": ["get", "name"],
      "text-size": 11,
      "text-offset": [0, 1.7],
      "text-anchor": "top",
      "text-max-width": 9,
      "text-font": ["Open Sans Regular", "Arial Unicode MS Regular"],
    },
    paint: {
      "text-color": "#0f172a",
      "text-halo-color": "#ffffff",
      "text-halo-width": 1.5,
    },
  });
}

export const INTERACTIVE_LAYERS = [
  COMPANY_CIRCLE_LAYER,
  COMPANY_COUNT_LAYER,
  AREA_CIRCLE_LAYER,
  AREA_LABEL_LAYER,
];
