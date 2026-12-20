import { spawnSync } from 'node:child_process';
import * as fs from 'node:fs';
import * as path from 'node:path';
import type { FullConfig } from '@playwright/test';
import { API_URL, MAKE_SAMPLES, MEDIA_DIR, MEDIA_FILES, pythonCommand } from './paths';

/** Generates the sample media if any file is missing, then makes sure the backend is mocked. */
export default async function globalSetup(_config: FullConfig): Promise<void> {
  const missing = MEDIA_FILES.filter((name) => !fs.existsSync(path.join(MEDIA_DIR, name)));
  if (missing.length > 0) {
    const python = pythonCommand();
    console.log(`[global-setup] generating sample media (${missing.join(', ')}) with ${python}`);
    const result = spawnSync(python, [MAKE_SAMPLES, MEDIA_DIR], { stdio: 'inherit' });
    if (result.error || result.status !== 0) {
      throw new Error(
        `could not generate the sample media: "${python} ${MAKE_SAMPLES} ${MEDIA_DIR}" ` +
          `${result.error ? `failed to start (${result.error.message})` : `exited with ${result.status}`}. ` +
          'FFmpeg (ffmpeg + ffprobe) must be on PATH.',
      );
    }
  }

  // The backend web server starts before this runs. With reuseExistingServer an already running
  // backend may be a real (paid) one: refuse to send it test uploads.
  try {
    const response = await fetch(`${API_URL}/api/health`);
    const health = (await response.json()) as { mock?: boolean };
    if (health.mock !== true) {
      throw new Error(
        `the backend at ${API_URL} is not in mock mode (DUBBING_MOCK=1). Stop it and let Playwright ` +
          'start the mock backend, so the browser tests do not call paid APIs.',
      );
    }
  } catch (err) {
    if (err instanceof Error && err.message.includes('not in mock mode')) throw err;
    console.warn(`[global-setup] could not check ${API_URL}/api/health: ${String(err)}`);
  }
}
