import type { FeatureCollection, Point } from "geojson";
import type { Map as MapLibreMap } from "maplibre-gl";
import { describe, expect, it } from "vitest";

import { separateOverlappingPins } from "./pinLayers";

/**
 * A flat-earth stand-in for MapLibre's projection: 1 degree = 100 pixels.
 *
 * The real projection is irrelevant to what is under test -- we care that
 * pins which land within a few pixels of each other come back further apart,
 * and that pins with room to breathe are not touched.
 */
const SCALE = 100;
const map = {
  project: ([lng, lat]: [number, number]) => ({ x: lng * SCALE, y: -lat * SCALE }),
  unproject: ([x, y]: [number, number]) => ({ lng: x / SCALE, lat: -y / SCALE }),
} as unknown as MapLibreMap;

type Props = Parameters<typeof separateOverlappingPins>[0]["features"][number]["properties"];

function pin(slug: string, lng: number, lat: number, kind = "company"): {
  type: "Feature";
  geometry: Point;
  properties: Props;
} {
  return {
    type: "Feature",
    geometry: { type: "Point", coordinates: [lng, lat] },
    properties: {
      kind: kind as Props["kind"],
      slug,
      name: slug,
      jobs: 1,
      companies: 1,
      locationId: 1,
      color: "#000",
      approximate: true,
    },
  };
}

function collection(
  ...features: ReturnType<typeof pin>[]
): FeatureCollection<Point, Props> {
  return { type: "FeatureCollection", features };
}

function pixelGap(
  result: FeatureCollection<Point, Props>,
  a: string,
  b: string,
): number {
  const find = (slug: string) => {
    const found = result.features.find((f) => f.properties.slug === slug);
    if (!found) throw new Error(`missing ${slug}`);
    const [lng, lat] = found.geometry.coordinates as [number, number];
    return map.project([lng, lat]);
  };
  const first = find(a);
  const second = find(b);
  return Math.hypot(first.x - second.x, first.y - second.y);
}

describe("separateOverlappingPins", () => {
  it("pulls apart two companies sharing one address", () => {
    // Same building: without this the second name is collision-hidden and the
    // pin reads as a dot with no company attached to it.
    const result = separateOverlappingPins(
      collection(pin("acme", 77.6, 12.97), pin("globex", 77.6, 12.97)),
      map,
    );
    expect(pixelGap(result, "acme", "globex")).toBeGreaterThanOrEqual(45);
  });

  it("leaves pins that already have room exactly where they are", () => {
    const original = collection(pin("acme", 77.6, 12.97), pin("globex", 78.6, 13.97));
    const result = separateOverlappingPins(original, map);
    expect(result.features[0]?.geometry.coordinates).toEqual([77.6, 12.97]);
    expect(result.features[1]?.geometry.coordinates).toEqual([78.6, 13.97]);
  });

  it("separates every member of a large pile-up", () => {
    const slugs = Array.from({ length: 9 }, (_, index) => `company-${index}`);
    const result = separateOverlappingPins(
      collection(...slugs.map((slug) => pin(slug, 77.6, 12.97))),
      map,
    );
    for (const a of slugs) {
      for (const b of slugs) {
        if (a >= b) continue;
        expect(pixelGap(result, a, b)).toBeGreaterThanOrEqual(45);
      }
    }
  });

  it("is stable regardless of the order the API returned them in", () => {
    const forward = separateOverlappingPins(
      collection(pin("acme", 77.6, 12.97), pin("globex", 77.6, 12.97)),
      map,
    );
    const reversed = separateOverlappingPins(
      collection(pin("globex", 77.6, 12.97), pin("acme", 77.6, 12.97)),
      map,
    );
    const place = (c: FeatureCollection<Point, Props>, slug: string) =>
      c.features.find((f) => f.properties.slug === slug)?.geometry.coordinates;
    expect(place(forward, "acme")).toEqual(place(reversed, "acme"));
    expect(place(forward, "globex")).toEqual(place(reversed, "globex"));
  });

  it("never moves a cluster, which stands for an area rather than a place", () => {
    const original = collection(
      pin("", 77.6, 12.97, "cluster"),
      pin("", 77.6, 12.97, "cluster"),
    );
    const result = separateOverlappingPins(original, map);
    expect(result).toBe(original);
  });
});
