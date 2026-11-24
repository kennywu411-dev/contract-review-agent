import { defineConfig, devices } from "@playwright/test";

// 端到端测试：回放模式（不调模型、不花钱），20 倍速播放录制的真实审查，把演示流程从头点到尾。
// cra serve 托管 web/out，先 npm run build。本机用已装的 Chrome，CI 上用 playwright install 的 Chromium。
const PORT = 8041;
const channel = process.env.CI ? undefined : "chrome";

export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  expect: { timeout: 20_000 },
  workers: 1,
  reporter: [["list"]],
  use: { baseURL: `http://127.0.0.1:${PORT}`, channel, trace: "retain-on-failure" },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"], channel, viewport: { width: 1440, height: 900 } }, testIgnore: /mobile\.spec\.ts/ },
    { name: "mobile", use: { ...devices["Pixel 7"], channel }, testMatch: /mobile\.spec\.ts/ },
  ],
  webServer: {
    command: `cd .. && uv run cra serve --port ${PORT}`,
    env: { CRA_MODE: "replay", CRA_REPLAY_SPEED: "20" },
    url: `http://127.0.0.1:${PORT}/api/health`,
    reuseExistingServer: false,
    timeout: 120_000,
  },
});
