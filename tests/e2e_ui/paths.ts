import * as fs from 'node:fs';
import * as path from 'node:path';

/** Folders and settings shared by the Playwright config, the global setup and the specs. */
export const UI_DIR = __dirname;
export const TESTS_DIR = path.resolve(UI_DIR, '..');
export const ROOT_DIR = path.resolve(TESTS_DIR, '..');
export const BACKEND_DIR = process.env.E2E_BACKEND_DIR ?? path.join(ROOT_DIR, 'backend');
export const FRONTEND_DIR = process.env.E2E_FRONTEND_DIR ?? path.join(ROOT_DIR, 'frontend');
export const CACHE_DIR = path.join(TESTS_DIR, '.cache');
export const MEDIA_DIR = process.env.E2E_MEDIA_DIR ?? path.join(CACHE_DIR, 'media');
export const UI_DATA_DIR = path.join(CACHE_DIR, 'ui-backend-data');
export const MAKE_SAMPLES = path.join(TESTS_DIR, 'fixtures', 'make_samples.py');

export const BACKEND_PORT = 8000;
export const FRONTEND_PORT = 3000;
export const API_URL = `http://localhost:${BACKEND_PORT}`;
export const APP_URL = `http://localhost:${FRONTEND_PORT}`;

/** Per-job timeout for the browser tests (mock pipeline on a 30 s clip). */
export const JOB_TIMEOUT_MS = Number(process.env.E2E_JOB_TIMEOUT_MS ?? 300_000);

/** PYTHON, else the backend's virtualenv, else python / python3 on PATH. */
export function pythonCommand(): string {
  if (process.env.PYTHON) return process.env.PYTHON;
  const venv = process.platform === 'win32'
    ? path.join(BACKEND_DIR, '.venv', 'Scripts', 'python.exe')
    : path.join(BACKEND_DIR, '.venv', 'bin', 'python');
  if (fs.existsSync(venv)) return venv;
  return process.platform === 'win32' ? 'python' : 'python3';
}

export const MEDIA_FILES = [
  'sample_30s.mp4',
  'sample_30s.mov',
  'no_speech.mp4',
  'no_audio.mp4',
  'long_12s.mp4',
  'not_a_video.txt',
  'fake.mp4',
] as const;

export function media(name: (typeof MEDIA_FILES)[number]): string {
  return path.join(MEDIA_DIR, name);
}

/** Same as SPEECH_INTERVALS in tests/fixtures/make_samples.py. */
export const SPEECH_INTERVALS: ReadonlyArray<readonly [number, number]> = [
  [1.0, 3.5],
  [4.2, 7.0],
  [8.0, 10.5],
  [12.0, 15.5],
  [17.0, 20.0],
  [22.0, 26.5],
];
