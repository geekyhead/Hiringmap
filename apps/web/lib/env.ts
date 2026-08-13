/**
 * Browser-visible configuration, validated once at module load.
 *
 * Next.js inlines `process.env.NEXT_PUBLIC_*` at build time only when the
 * property is accessed literally, so each one is spelled out rather than read
 * from a loop. A missing required value fails the build instead of surfacing
 * as `undefined` inside a fetch URL at runtime.
 */

export type RawEnv = {
  apiBaseUrl: string | undefined;
  mapTileProvider: string | undefined;
  maptilerKey: string | undefined;
  protomapsUrl: string | undefined;
  supabaseUrl: string | undefined;
  supabaseAnonKey: string | undefined;
};

const raw: RawEnv = {
  apiBaseUrl: process.env.NEXT_PUBLIC_API_BASE_URL,
  mapTileProvider: process.env.NEXT_PUBLIC_MAP_TILE_PROVIDER,
  maptilerKey: process.env.NEXT_PUBLIC_MAPTILER_KEY,
  protomapsUrl: process.env.NEXT_PUBLIC_PROTOMAPS_URL,
  supabaseUrl: process.env.NEXT_PUBLIC_SUPABASE_URL,
  supabaseAnonKey: process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY,
};

export const TILE_PROVIDERS = ["maptiler", "protomaps"] as const;
export type TileProvider = (typeof TILE_PROVIDERS)[number];

export type Env = {
  /** Origin of the FastAPI backend, no trailing slash. */
  apiBaseUrl: string;
  /** Swappable so we are never locked to one tile vendor. */
  mapTileProvider: TileProvider;
  maptilerKey: string | undefined;
  protomapsUrl: string | undefined;
  supabaseUrl: string | undefined;
  supabaseAnonKey: string | undefined;
};

class EnvError extends Error {
  constructor(message: string) {
    super(`Invalid environment: ${message}. See .env.example at the repo root.`);
    this.name = "EnvError";
  }
}

function required(name: string, value: string | undefined): string {
  if (value === undefined || value === "") {
    throw new EnvError(`${name} is required but missing`);
  }
  return value;
}

function tileProvider(value: string | undefined): TileProvider {
  const candidate = value ?? "maptiler";
  const match = TILE_PROVIDERS.find((provider) => provider === candidate);
  if (match === undefined) {
    throw new EnvError(
      `NEXT_PUBLIC_MAP_TILE_PROVIDER must be one of ${TILE_PROVIDERS.join(", ")}, got "${candidate}"`,
    );
  }
  return match;
}

function stripTrailingSlash(value: string): string {
  return value.endsWith("/") ? value.slice(0, -1) : value;
}

export function parseEnv(source: RawEnv): Env {
  return {
    apiBaseUrl: stripTrailingSlash(required("NEXT_PUBLIC_API_BASE_URL", source.apiBaseUrl)),
    mapTileProvider: tileProvider(source.mapTileProvider),
    maptilerKey: source.maptilerKey,
    protomapsUrl: source.protomapsUrl,
    supabaseUrl: source.supabaseUrl,
    supabaseAnonKey: source.supabaseAnonKey,
  };
}

let cached: Env | undefined;

/**
 * Validated environment, computed on first use.
 *
 * Lazy on purpose: evaluating at module load would make merely importing this
 * file throw in any context that has not set the variables, including tests
 * and tooling that only wants the types.
 */
export function getEnv(): Env {
  cached ??= parseEnv(raw);
  return cached;
}
