/**
 * Copy MapLibre's worker into public/ so it can be served as a real module.
 *
 * maplibre-gl v6 spawns `new Worker(url, { type: "module" })`. Next's bundler
 * does not emit that worker as an asset, so the request 404s, the dev server
 * answers with an HTML error page, and the browser refuses it for having a
 * non-JavaScript MIME type. The worker then never starts, which means the
 * style is never parsed, the map's `load` event never fires, and you get a
 * blank canvas with no error anywhere obvious.
 *
 * Copying both files keeps the worker's relative import of the shared chunk
 * working. Runs before dev and before build.
 */

import { copyFile, mkdir } from "node:fs/promises";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";

const require = createRequire(import.meta.url);

const FILES = ["maplibre-gl-worker.mjs", "maplibre-gl-shared.mjs"];
const DESTINATION = join(process.cwd(), "public", "maplibre");

async function main() {
  const distDir = dirname(require.resolve("maplibre-gl/dist/maplibre-gl.mjs"));
  await mkdir(DESTINATION, { recursive: true });
  for (const file of FILES) {
    await copyFile(join(distDir, file), join(DESTINATION, file));
  }
  console.log(`maplibre worker copied to public/maplibre (${FILES.length} files)`);
}

main().catch((error) => {
  console.error("Failed to copy the MapLibre worker:", error);
  process.exit(1);
});
