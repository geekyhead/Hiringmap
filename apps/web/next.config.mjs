/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // The monorepo root is a level up; without this Next traces the wrong tree
  // when it collects files for output.
  outputFileTracingRoot: new URL("../../", import.meta.url).pathname,
  typedRoutes: true,
  // Next 16 refuses to serve dev chunks to a host it considers cross-origin,
  // so opening the dev server on the loopback IP rather than "localhost"
  // returns 403 for the lazily imported map bundle -- and the map sits on
  // "Loading" forever with nothing in the console explaining why. Dev only.
  allowedDevOrigins: ["127.0.0.1", "localhost", "0.0.0.0"],
  images: {
    // Logos are served from our own CDN, never hotlinked from a third party.
    // The concrete host lands in Phase 2 with S3_PUBLIC_BASE_URL.
    remotePatterns: [],
  },
};

export default nextConfig;
