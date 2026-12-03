import { basePath } from "./tests/paths";
import { defineConfig } from "@playwright/test";
export default defineConfig({
  testMatch: "**/*.spec.ts",
  testDir: "./tests",
  fullyParallel: false,
  workers: 1,
  use: {
    baseURL: "http://127.0.0.1:3177",
    channel: "chrome",
    headless: true,
    viewport: { width: 1440, height: 950 },
  },
  webServer: {
    command: "node tests/static-server.mjs",
    url: "http://127.0.0.1:3177" + basePath + "/",
    reuseExistingServer: false,
  },
});
