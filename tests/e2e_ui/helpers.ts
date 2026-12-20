import { expect, type Locator, type Page } from '@playwright/test';
import { JOB_TIMEOUT_MS } from './paths';

/** The four steps the UI shows, in order (data-testid = `stage-${key}`). */
export const STAGES = ['transcribing', 'translating', 'generating-voice', 'syncing-lips'] as const;

const UPLOAD_PROGRESS_KEY = 'e2e:upload-progress';

/** True for a checked checkbox / radio, or aria-checked / aria-pressed = "true". */
async function isOn(locator: Locator): Promise<boolean> {
  return locator.evaluate((el) => {
    if (el instanceof HTMLInputElement && (el.type === 'checkbox' || el.type === 'radio')) return el.checked;
    const aria = el.getAttribute('aria-checked') ?? el.getAttribute('aria-pressed');
    if (aria !== null) return aria === 'true';
    const input = el.querySelector('input[type="checkbox"], input[type="radio"]');
    return input instanceof HTMLInputElement ? input.checked : false;
  });
}

/** Click; if the element is visually hidden, dispatch the click instead. */
async function activate(locator: Locator): Promise<void> {
  try {
    await locator.click({ timeout: 5_000 });
  } catch {
    await locator.dispatchEvent('click');
  }
}

export async function chooseFile(page: Page, file: string): Promise<void> {
  await page.getByTestId('file-input').setInputFiles(file);
}

export async function pickLanguage(page: Page, code: string): Promise<void> {
  const option = page.getByTestId(`language-option-${code}`);
  if (!(await isOn(option))) await activate(option);
  await expect.poll(() => isOn(option), { message: `language-option-${code} should be selected` }).toBe(true);
}

export async function setConsent(page: Page, value: boolean): Promise<void> {
  const box = page.getByTestId('consent-checkbox');
  if ((await isOn(box)) !== value) await activate(box);
  await expect.poll(() => isOn(box), { message: `consent should be ${value}` }).toBe(value);
}

/** Opens the upload form, chooses the file, picks the language and ticks consent. */
export async function fillForm(page: Page, file: string, language: string): Promise<void> {
  await page.goto('/');
  await chooseFile(page, file);
  await pickLanguage(page, language);
  await setConsent(page, true);
}

/** Clicks Translate and waits for /jobs/{id}. Returns the job id. */
export async function submitAndOpenJob(page: Page): Promise<string> {
  const button = page.getByTestId('translate-button');
  await expect(button).toBeEnabled({ timeout: 30_000 }); // the form probes the file's duration first
  await button.click();
  await page.waitForURL(/\/jobs\/[^/?#]+/, { timeout: 120_000 });
  const match = /\/jobs\/([^/?#]+)/.exec(page.url());
  return match ? decodeURIComponent(match[1]) : '';
}

/**
 * Records every state of `upload-progress` in sessionStorage (it survives the navigation to the
 * job page), because a local upload can be over before an assertion gets to see it.
 */
export async function recordUploadProgress(page: Page): Promise<void> {
  await page.addInitScript((key: string) => {
    const check = () => {
      const el = document.querySelector('[data-testid="upload-progress"]');
      if (!el) return;
      const sample = (el.textContent ?? '').trim();
      const seen: string[] = JSON.parse(sessionStorage.getItem(key) ?? '[]');
      if (seen[seen.length - 1] !== sample) {
        seen.push(sample);
        sessionStorage.setItem(key, JSON.stringify(seen.slice(-100)));
      }
    };
    new MutationObserver(check).observe(document, {
      subtree: true,
      childList: true,
      characterData: true,
      attributes: true,
    });
  }, UPLOAD_PROGRESS_KEY);
}

export async function seenUploadProgress(page: Page): Promise<string[]> {
  const raw = await page.evaluate((key) => sessionStorage.getItem(key), UPLOAD_PROGRESS_KEY);
  return raw ? (JSON.parse(raw) as string[]) : [];
}

/** Slows uploads down (Chromium DevTools protocol) so the upload progress is really rendered. */
export async function throttleUploads(page: Page, bytesPerSecond: number): Promise<() => Promise<void>> {
  try {
    const cdp = await page.context().newCDPSession(page);
    await cdp.send('Network.enable');
    await cdp.send('Network.emulateNetworkConditions', {
      offline: false,
      latency: 0,
      downloadThroughput: -1,
      uploadThroughput: bytesPerSecond,
    });
    return async () => {
      await cdp
        .send('Network.emulateNetworkConditions', {
          offline: false,
          latency: 0,
          downloadThroughput: -1,
          uploadThroughput: -1,
        })
        .catch(() => undefined);
      await cdp.detach().catch(() => undefined);
    };
  } catch {
    return async () => undefined; // not available: the MutationObserver record still works
  }
}

export interface StageSnapshot {
  ms: number;
  states: (string | null)[];
}

async function readStates(page: Page): Promise<(string | null)[]> {
  return page.evaluate(
    (ids) => ids.map((id) => document.querySelector(`[data-testid="${id}"]`)?.getAttribute('data-state') ?? null),
    STAGES.map((s) => `stage-${s}`),
  );
}

async function errorText(page: Page): Promise<string | null> {
  return page.evaluate(() => document.querySelector('[data-testid="error-message"]')?.textContent ?? null);
}

/** Polls the four steps every 250 ms until all are "done"; returns every distinct snapshot. */
export async function waitForAllStagesDone(page: Page, timeoutMs = JOB_TIMEOUT_MS): Promise<StageSnapshot[]> {
  const started = Date.now();
  const snapshots: StageSnapshot[] = [];
  for (;;) {
    const states = await readStates(page);
    const last = snapshots[snapshots.length - 1];
    if (!last || last.states.join() !== states.join()) snapshots.push({ ms: Date.now() - started, states });
    if (states.every((s) => s === 'done')) return snapshots;
    if (states.includes('failed')) {
      throw new Error(`a step failed: ${JSON.stringify(states)}; error-message: ${await errorText(page)}`);
    }
    if (Date.now() - started > timeoutMs) {
      throw new Error(
        `the steps did not all reach "done" within ${timeoutMs} ms; history: ${JSON.stringify(snapshots)}`,
      );
    }
    await page.waitForTimeout(250);
  }
}

/** Steps finish in order: never a later step done while an earlier one is not, never un-done. */
export function expectStagesInOrder(snapshots: StageSnapshot[]): void {
  for (const { states } of snapshots) {
    const firstNotDone = states.findIndex((s) => s !== 'done');
    if (firstNotDone >= 0) {
      const laterDone = states.slice(firstNotDone + 1).some((s) => s === 'done');
      expect(laterDone, `a later step was done before an earlier one: ${JSON.stringify(states)}`).toBe(false);
    }
  }
  STAGES.forEach((stage, i) => {
    let done = false;
    for (const { states } of snapshots) {
      if (states[i] === 'done') done = true;
      else expect(done, `stage-${stage} went from done back to ${states[i]}`).toBe(false);
    }
  });
}

export async function videoSrc(video: Locator): Promise<string> {
  return video.evaluate((el) => {
    const v = el as HTMLVideoElement;
    return v.getAttribute('src') || v.querySelector('source')?.getAttribute('src') || v.currentSrc || '';
  });
}

/**
 * Waits for the video's metadata. Returns null when it plays, or the reason it cannot (bundled
 * Chromium has no H.264/AAC decoder: readyState stays 0 and video.error is set).
 */
export async function videoUnplayableReason(video: Locator, timeoutMs = 20_000): Promise<string | null> {
  return video.evaluate(async (el, ms) => {
    const v = el as HTMLVideoElement;
    const support = document.createElement('video').canPlayType('video/mp4; codecs="avc1.640028, mp4a.40.2"');
    if (support === '') return 'this browser cannot play H.264/AAC MP4';
    const started = Date.now();
    if (v.readyState < 1 && v.preload === 'none') v.load();
    while (v.readyState < 1 && !v.error && Date.now() - started < ms) {
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    if (v.error) return `video error ${v.error.code}: ${v.error.message}`;
    if (v.readyState < 1) return `no metadata after ${ms} ms (readyState ${v.readyState})`;
    return null;
  }, timeoutMs);
}

/** Seeks (muted) to `seconds`, plays briefly so timeupdate fires, then pauses. */
export async function seekVideo(video: Locator, seconds: number): Promise<void> {
  await video.evaluate(async (el, t) => {
    const v = el as HTMLVideoElement;
    v.muted = true;
    await new Promise<void>((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error(`no "seeked" event (readyState ${v.readyState})`)), 15_000);
      v.addEventListener('seeked', () => {
        clearTimeout(timer);
        resolve();
      }, { once: true });
      v.currentTime = t;
    });
    try {
      await v.play();
      await new Promise((resolve) => setTimeout(resolve, 400));
    } catch {
      // autoplay refused: the seek alone must update the overlay
    }
    v.pause();
  }, seconds);
}
