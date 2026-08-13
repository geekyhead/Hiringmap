/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // The monorepo root is a level up; without this Next traces the wrong tree
  // when it collects files for output.
  outputFileTracingRoot: new URL("../../", import.meta.url).pathname,
  typedRoutes: true,
  images: {
    // Logos are served from our own CDN, never hotlinked from a third party.
    // The concrete host lands in Phase 2 with S3_PUBLIC_BASE_URL.
    remotePatterns: [],
  },
};

export default nextConfig;
