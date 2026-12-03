import type { NextConfig } from "next";
import { buildEnvironment, resolveBasePath } from "./base-path.mjs";
const environment = buildEnvironment();
const basePath = resolveBasePath(environment);
if (environment.NEXT_PUBLIC_API_URL) {
  const api = new URL(environment.NEXT_PUBLIC_API_URL);
  if (
    !["http:", "https:"].includes(api.protocol) ||
    api.pathname !== "/" ||
    api.search ||
    api.hash ||
    api.username ||
    api.password
  )
    throw new Error(
      "NEXT_PUBLIC_API_URL must be an HTTP(S) origin without an application path",
    );
}
const config: NextConfig = {
  basePath,
  env: {
    NEXT_PUBLIC_BASE_PATH: basePath,
    NEXT_PUBLIC_API_URL: environment.NEXT_PUBLIC_API_URL || "",
  },
  output: "export",
  trailingSlash: true,
  images: { unoptimized: true },
  experimental: { cpus: 1 },
};
export default config;
