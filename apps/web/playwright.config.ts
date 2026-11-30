import { randomBytes } from "node:crypto";
import { defineConfig } from "@playwright/test";

const privateTest = process.env.DASHBOARD_TEST_PRIVATE === "1";
if (privateTest) {
  process.env.DASHBOARD_TEST_TOKEN ??= randomBytes(32).toString("hex");
  process.env.DASHBOARD_TEST_OWNER ??= "pw-" + randomBytes(12).toString("hex");
}

export default defineConfig({
  testDir: "./tests",
  use: { baseURL: "http://127.0.0.1:3100" },
  webServer: [
    {
      command: privateTest
        ? "cd ../api && uv run --locked python -m uvicorn dashboard_support:create_app --factory --app-dir tests --host 127.0.0.1 --port 8100"
        : "cd ../api && uv run --locked uvicorn incident_api.main:app --host 127.0.0.1 --port 8100",
      env: { OPENAI_API_KEY: "", DASHBOARD_LIVE_ENABLED: "0" },
      url: "http://127.0.0.1:8100/healthz",
      timeout: 30_000,
    },
    {
      command: "npm run start -- --hostname 127.0.0.1 --port 3100",
      url: "http://127.0.0.1:3100",
      env: { API_BASE_URL: "http://127.0.0.1:8100" },
      timeout: 30_000,
    },
  ],
});
