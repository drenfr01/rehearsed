import { defineConfig, devices } from '@playwright/test';

const BACKEND_URL = process.env['E2E_API_URL'] ?? 'http://127.0.0.1:8001';
const FRONTEND_URL = process.env['E2E_FRONTEND_URL'] ?? 'http://127.0.0.1:4201';
const SKIP_BACKEND_WEBSERVER = process.env['E2E_SKIP_BACKEND_SERVER'] === 'true';
const REUSE_EXISTING_SERVER = process.env['E2E_REUSE_SERVER'] === 'true';

export default defineConfig({
  testDir: './e2e-fullstack',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 60000,
  reporter: 'list',
  use: {
    baseURL: FRONTEND_URL,
    trace: 'retain-on-failure',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],
  webServer: [
    ...(!SKIP_BACKEND_WEBSERVER
      ? [
          {
            command: 'uv run python scripts/run_e2e_server.py --host 127.0.0.1 --port 8001',
            cwd: '../backend',
            url: `${BACKEND_URL}/health`,
            reuseExistingServer: REUSE_EXISTING_SERVER,
            timeout: 120000,
          },
        ]
      : []),
    {
      command: 'node e2e-fullstack/serve-dist.mjs',
      url: FRONTEND_URL,
      reuseExistingServer: REUSE_EXISTING_SERVER,
      timeout: 30000,
    },
  ],
});
