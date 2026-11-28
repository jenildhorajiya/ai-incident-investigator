import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./tests",
  use: { baseURL: "http://127.0.0.1:3100" },
  webServer: [
    {
      command: "cd ../api && uv run --locked uvicorn incident_api.main:app --host 127.0.0.1 --port 8100",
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
