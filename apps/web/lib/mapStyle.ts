import { getEnv } from "./env";

/** India, roughly. The default camera. */
export const INDIA_BOUNDS: [number, number, number, number] = [68.1, 6.5, 97.4, 35.7];
export const INDIA_CENTER: [number, number] = [78.9, 20.6];
export const INDIA_ZOOM = 4.2;

/**
 * A keyless CARTO basemap so `pnpm dev` renders a real map with no signup.
 *
 * This is a development default, not a production choice: CARTO's free
 * basemaps carry attribution and fair-use terms. Set NEXT_PUBLIC_MAP_TILE_PROVIDER
 * to maptiler or protomaps with the matching key before launch — which is why
 * the provider is an env var rather than a constant.
 */
const CARTO_POSITRON = "https://basemaps.cartocdn.com/gl/positron-gl-style/style.json";

export function mapStyleUrl(): string {
  const env = getEnv();
  if (env.mapTileProvider === "maptiler" && env.maptilerKey) {
    return `https://api.maptiler.com/maps/dataviz/style.json?key=${env.maptilerKey}`;
  }
  if (env.mapTileProvider === "protomaps" && env.protomapsUrl) {
    return env.protomapsUrl;
  }
  return CARTO_POSITRON;
}

export function usingFallbackTiles(): boolean {
  const env = getEnv();
  if (env.mapTileProvider === "maptiler") return !env.maptilerKey;
  if (env.mapTileProvider === "protomaps") return !env.protomapsUrl;
  return true;
}
