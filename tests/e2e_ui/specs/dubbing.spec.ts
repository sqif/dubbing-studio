import { expect, test, type Page } from '@playwright/test';
import {
  chooseFile,
  expectStagesInOrder,
  fillForm,
  pickLanguage,
  recordUploadProgress,
  seekVideo,
  seenUploadProgress,
  setConsent,
  STAGES,
  submitAndOpenJob,
  throttleUploads,
  videoSrc,
  videoUnplayableReason,
  waitForAllStagesDone,
} from '../helpers';
import { JOB_TIMEOUT_MS, media, SPEECH_INTERVALS } from '../paths';

/** Mock translations start with these (fillers may follow), see docs/API_CONTRACT.md. */
const MOCK_PREFIX = { ar: 'هذا هو السطر رقم', fr: 'Ceci est la ligne' } as const;
const ARABIC = /[\u0600-\u06FF]/;

/**
 * Seeks the dubbed video into the first speech line and checks the subtitle overlay. Skipped (and
 * annotated) when the browser cannot play the MP4, e.g. Playwright's bundled Chromium (no H.264).
 */
async function checkSubtitleOverlay(page: Page, lang: 'ar' | 'fr', dir: 'rtl' | 'ltr', text: RegExp | string) {
  const dubbed = page.getByTestId('dubbed-video');
  const reason = await videoUnplayableReason(dubbed);
  if (reason !== null) {
    const note = `subtitle overlay not checked: ${reason}. Run with PW_CHANNEL=msedge or PW_CHANNEL=chrome.`;
    test.info().annotations.push({ type: 'skipped-check', description: note });
    console.warn(note);
    return;
  }
  const [start, end] = SPEECH_INTERVALS[0];
  await seekVideo(dubbed, (start + end) / 2 - 0.5);
  await page.getByRole('switch', { name: 'Show subtitles' }).check(); // subtitles are off by default
  const overlay = page.getByTestId('subtitle-overlay');
  await expect(overlay).toContainText(text); // always rendered; filled while a line plays
  await expect(overlay).toBeVisible();
  await expect(overlay).toHaveAttribute('dir', dir);
  await expect(overlay).toHaveAttribute('lang', lang);
}

test.describe('upload form', () => {
  test('Translate stays disabled until a file, a language and consent are given', async ({ page }) => {
    await page.goto('/');
    const button = page.getByTestId('translate-button');
    await expect(button).toBeDisabled();

    await chooseFile(page, media('sample_30s.mp4'));
    await expect(page.getByTestId('selected-file')).toContainText('sample_30s.mp4');
    await expect(button).toBeDisabled();

    await pickLanguage(page, 'fr');
    await expect(button).toBeDisabled();

    await setConsent(page, true);
    await expect(button).toBeEnabled({ timeout: 30_000 });

    await setConsent(page, false);
    await expect(button).toBeDisabled();
  });

  test('an unsupported file shows an error message', async ({ page }) => {
    await page.goto('/');
    await chooseFile(page, media('not_a_video.txt'));
    await pickLanguage(page, 'fr');
    await setConsent(page, true);
    // the form may reject the file right away, or only after the API answers 415
    const button = page.getByTestId('translate-button');
    if (await button.isEnabled()) await button.click();
    const error = page.getByTestId('error-message');
    await expect(error).toBeVisible();
    await expect(error).toContainText(/mp4|mov|unsupported|not supported|video/i);
    await expect(page).not.toHaveURL(/\/jobs\//);
  });
});

test.describe('dubbing jobs (mock backend)', () => {
  test('Arabic: progress in order, side-by-side result, right-to-left text', async ({ page }) => {
    await recordUploadProgress(page);
    await fillForm(page, media('sample_30s.mp4'), 'ar');
    const release = await throttleUploads(page, 3 * 1024 * 1024); // ~3 s for the 8 MB sample
    const jobId = await submitAndOpenJob(page);
    await release();
    expect(jobId).not.toBe('');

    const uploadStates = await seenUploadProgress(page);
    expect(uploadStates.length, 'upload-progress should be shown while the file is sent').toBeGreaterThan(0);

    const snapshots = await waitForAllStagesDone(page);
    expectStagesInOrder(snapshots);

    const result = page.getByTestId('result-section');
    await expect(result).toBeVisible();
    expect(await videoSrc(page.getByTestId('original-video'))).toMatch(/\/original/);
    expect(await videoSrc(page.getByTestId('dubbed-video'))).toMatch(/\/result/);

    const table = page.getByTestId('transcript-table'); // appears once the transcript has loaded
    await expect(table).toBeVisible();
    const translated = table.locator('[lang|="ar"]');
    await expect.poll(() => translated.count()).toBeGreaterThanOrEqual(SPEECH_INTERVALS.length);
    const dirs = await translated.evaluateAll((cells) => cells.map((c) => c.getAttribute('dir')));
    expect(dirs.every((d) => d === 'rtl'), `translated cells dir: ${JSON.stringify(dirs)}`).toBe(true);
    await expect(table).toContainText(MOCK_PREFIX.ar);

    await checkSubtitleOverlay(page, 'ar', 'rtl', ARABIC);

    const download = page.getByTestId('download-button');
    await expect(download).toHaveAttribute('href', /download=1/);
    const href = await download.getAttribute('href');
    const response = await page.request.get(new URL(href ?? '', page.url()).toString());
    expect(response.status()).toBe(200);
    expect(response.headers()['content-disposition'] ?? '').toMatch(/attachment.*_ar\.mp4/i);
    await expect(page.getByTestId('download-srt')).toHaveAttribute('href', /subtitles\.srt/);
    await expect(page.getByTestId('download-vtt')).toHaveAttribute('href', /subtitles\.vtt/);

    await expect(page.getByTestId('warnings')).toContainText(/face/i);
    await expect(page.getByTestId('overall-progress')).toHaveAttribute('aria-valuenow', /^100(\.0+)?$/);
  });

  test('French: completes and the overlay is left-to-right', async ({ page }) => {
    await fillForm(page, media('sample_30s.mp4'), 'fr');
    await submitAndOpenJob(page);
    expectStagesInOrder(await waitForAllStagesDone(page));
    await expect(page.getByTestId('result-section')).toBeVisible();

    const table = page.getByTestId('transcript-table');
    await expect(table).toBeVisible();
    const translated = table.locator('[lang|="fr"]');
    await expect.poll(() => translated.count()).toBeGreaterThanOrEqual(SPEECH_INTERVALS.length);
    const dirs = await translated.evaluateAll((cells) => cells.map((c) => c.getAttribute('dir')));
    expect(dirs.every((d) => d === 'ltr'), `translated cells dir: ${JSON.stringify(dirs)}`).toBe(true);
    await expect(table).toContainText(MOCK_PREFIX.fr);

    await checkSubtitleOverlay(page, 'fr', 'ltr', MOCK_PREFIX.fr);
  });

  test('a video without speech ends with a "no speech" error on the Transcribing step', async ({ page }) => {
    await fillForm(page, media('no_speech.mp4'), 'fr');
    await submitAndOpenJob(page);

    const error = page.getByTestId('error-message');
    await expect(error).toBeVisible({ timeout: JOB_TIMEOUT_MS });
    await expect(error).toContainText(/speech/i);
    // a failed job keeps the stage that was running: transcribing for NO_SPEECH
    await expect(page.getByTestId('stage-transcribing')).toHaveAttribute('data-state', 'failed');
    const failed = page.locator(STAGES.map((s) => `[data-testid="stage-${s}"][data-state="failed"]`).join(', '));
    await expect(failed).toHaveCount(1);
    await expect(page.getByTestId('result-section')).not.toBeVisible();
  });
});
