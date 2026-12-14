import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Keep output tracing inside this app instead of the parent user's workspace.
  outputFileTracingRoot: process.cwd(),
};

export default nextConfig;
