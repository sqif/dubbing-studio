import type { NextConfig } from "next";

// The public demo (GitHub Pages) is a static export served from /dubbing-studio.
// Build it with: npm run build:demo
const demo = process.env.NEXT_PUBLIC_DEMO === "1";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  ...(demo
    ? { output: "export" as const, distDir: ".next-demo", basePath: "/dubbing-studio", trailingSlash: true, images: { unoptimized: true } }
    : {}),
};

export default nextConfig;
