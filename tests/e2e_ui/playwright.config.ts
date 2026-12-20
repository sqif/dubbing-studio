import { defineConfig, devices } from '@playwright/test';
import {
  API_URL,
  APP_URL,
  BACKEND_DIR,
  BACKEND_PORT,
  FRONTEND_DIR,
  FRONTEND_PORT,
  UI_DATA_DIR,
  pythonCommand,
} from './paths';

/**
 * Browser channel. Playwright's bundled Chromium cannot play H.264/AAC, so locally (and on
 * Windows, where Edge is always installed) the tests use Microsoft Edge; in CI the bundled
 * Chromium, where only the playback / subtitle-overlay checks are skipped.
 * Override with PW_CHANNEL=msedge | chrome | chromium (chromium = bundled build).
 */
function browserChannel(): string | undefined {
  const requested = process.env.PW_CHANNEL;
  if (requested !== undefined && requested !== '') return requested === 'chromium' ? undefined : requested;
  if (process.env.CI) return undefined;
  return process.platform === 'win32' ? 'msedge' : undefined;
}

const python = pythonCommand();

export default defineConfig({
  testDir: './specs',
  globalSetup: './global-setup.ts',
  timeout: 10 * 60_000,
  expect: { timeout: 20_000 },
  fullyParallel: false,
  workers: 1, // one embedded worker in the backend: jobs run one after another anyway
  retries: process.env.CI ? 1 : 0,
  reporter: [['list'], ['html', { open: 'never' }]],
  outputDir: 'test-results',
  use: {
    baseURL: APP_URL,
    trace: 'retain-on-failure',
    // RECORD=1 (used by the GitHub Actions preview) saves a screenshot and a video of every test
    screenshot: process.env.RECORD ? 'on' : 'only-on-failure',
    video: process.env.RECORD ? 'on' : 'off',
    actionTimeout: 30_000,
    navigationTimeout: 120_000,
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'], channel: browserChannel() },
    },
  ],
  webServer: [
    {
      // the backend in mock mode: only FFmpeg needed, no API keys
      command: `"${python}" -m uvicorn app.main:app --host 127.0.0.1 --port ${BACKEND_PORT} --log-level warning`,
      cwd: BACKEND_DIR,
      url: `http://127.0.0.1:${BACKEND_PORT}/api/health`,
      env: {
        DUBBING_MOCK: '1',
        EMBEDDED_WORKER: '1',
        DATA_DIR: UI_DATA_DIR,
        MOCK_SOURCE_LANGUAGE: 'de',
        MAX_UPLOAD_MB: '500',
        MAX_DURATION_SEC: '300',
        WORKER_POLL_SEC: '0.25',
        CORS_ORIGINS: `${APP_URL},http://127.0.0.1:${FRONTEND_PORT}`,
        PYTHONUNBUFFERED: '1',
      },
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
      stdout: 'ignore',
      stderr: 'pipe',
    },
    {
      command: 'npm run dev',
      cwd: FRONTEND_DIR,
      url: APP_URL,
      env: {
        NEXT_PUBLIC_API_URL: API_URL,
        PORT: String(FRONTEND_PORT),
        NEXT_TELEMETRY_DISABLED: '1',
      },
      reuseExistingServer: !process.env.CI,
      timeout: 240_000,
      stdout: 'ignore',
      stderr: 'pipe',
    },
  ],
});
