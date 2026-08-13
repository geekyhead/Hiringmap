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

export function setPinData(map: MapLibreMap, response: MapPinsResponse): void {
  const source = map.getSource(PIN_SOURCE) as GeoJSONSource | undefined;
  source?.setData(pinsToGeoJson(response));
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
