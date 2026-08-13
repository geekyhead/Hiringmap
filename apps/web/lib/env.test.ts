import { describe, expect, it } from "vitest";

import { parseEnv } from "./env";

const base = {
  apiBaseUrl: "http://localhost:8000",
  mapTileProvider: undefined,
  maptilerKey: undefined,
  protomapsUrl: undefined,
  supabaseUrl: undefined,
  supabaseAnonKey: undefined,
} as const;

describe("parseEnv", () => {
  it("defaults the tile provider to maptiler", () => {
    expect(parseEnv(base).mapTileProvider).toBe("maptiler");
  });

  it("accepts protomaps so we are not locked to one vendor", () => {
    expect(parseEnv({ ...base, mapTileProvider: "protomaps" }).mapTileProvider).toBe("protomaps");
  });

  it("rejects an unknown tile provider instead of failing at first paint", () => {
    expect(() => parseEnv({ ...base, mapTileProvider: "google" })).toThrow(/must be one of/);
  });

  it("requires the API base URL", () => {
    expect(() => parseEnv({ ...base, apiBaseUrl: undefined })).toThrow(/required but missing/);
  });

  it("treats an empty string as missing", () => {
    expect(() => parseEnv({ ...base, apiBaseUrl: "" })).toThrow(/required but missing/);
  });

  it("strips a trailing slash so request paths do not double up", () => {
    expect(parseEnv({ ...base, apiBaseUrl: "http://localhost:8000/" }).apiBaseUrl).toBe(
      "http://localhost:8000",
    );
  });
});
