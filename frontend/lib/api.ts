/**
 * Typed client for the dubbing backend.
 *
 * Everything here mirrors docs/API_CONTRACT.md. If a name changes there, change it here too.
 */
import { formatLimitDuration, formatMegabytes } from "./format";

/* ------------------------------------------------------------------ */
/* Base URL                                                            */
/* ------------------------------------------------------------------ */

export const DEFAULT_API_URL = "http://localhost:8000";

function normalizeBaseUrl(raw: string): string {
  const trimmed = raw.trim().replace(/\/+$/, "");
  return trimmed === "" ? DEFAULT_API_URL : trimmed;
}

/** Backend origin, from NEXT_PUBLIC_API_URL (inlined at build time). */
export const API_BASE: string = normalizeBaseUrl(process.env.NEXT_PUBLIC_API_URL ?? DEFAULT_API_URL);

/** Turns a path from the API ("/api/jobs/…") into an absolute URL on the backend. */
export function apiUrl(pathOrUrl: string): string {
  if (/^[a-z][a-z\d+.-]*:\/\//i.test(pathOrUrl)) return pathOrUrl;
  return `${API_BASE}${pathOrUrl.startsWith("/") ? "" : "/"}${pathOrUrl}`;
}

/** Appends a query string ("download=1") to a URL that may already have one. */
export function withQuery(url: string, query: string): string {
  return `${url}${url.includes("?") ? "&" : "?"}${query}`;
}

/** "/api/jobs/{id}{suffix}" */
export function jobPath(id: string, suffix = ""): string {
  return `/api/jobs/${encodeURIComponent(id)}${suffix}`;
}

/* ------------------------------------------------------------------ */
/* Types                                                               */
/* ------------------------------------------------------------------ */

export type LanguageCode = "ar" | "fr" | "ru" | "es" | "en";

export const LANGUAGE_CODES: readonly LanguageCode[] = ["ar", "fr", "ru", "es", "en"];

export function isLanguageCode(value: unknown): value is LanguageCode {
  return typeof value === "string" && (LANGUAGE_CODES as readonly string[]).includes(value);
}

/** One entry of `GET /api/languages`. */
export interface Language {
  code: LanguageCode;
  name: string;
  native: string;
  rtl: boolean;
}

export type JobStatus = "queued" | "processing" | "completed" | "failed";

export type PipelineStage =
  | "extracting_audio"
  | "separating_audio"
  | "transcribing"
  | "translating"
  | "generating_voice"
  | "syncing_lips"
  | "merging";

export type JobStage = "queued" | PipelineStage | "completed" | "failed";

export type ErrorCode =
  | "UNSUPPORTED_FILE"
  | "FILE_TOO_LARGE"
  | "VIDEO_TOO_LONG"
  | "NO_AUDIO_TRACK"
  | "UNSUPPORTED_LANGUAGE"
  | "CONSENT_REQUIRED"
  | "JOB_NOT_FOUND"
  | "RESULT_NOT_READY"
  | "NO_SPEECH"
  | "SAME_LANGUAGE"
  | "MISSING_API_KEY"
  | "PROVIDER_ERROR"
  | "INTERNAL_ERROR";

/** `{"code": "...", "message": "..."}`. `code` is usually an ErrorCode, but unknown codes are tolerated. */
export interface ApiErrorInfo {
  code: string;
  message: string;
}

/** Body of every 4xx/5xx response. */
export interface ApiErrorBody {
  error: ApiErrorInfo;
}

export interface JobMetrics {
  lines: number;
  max_start_offset: number;
  max_end_offset: number;
  mean_end_offset: number;
  lipsync_coverage: number;
}

export interface Job {
  id: string;
  status: JobStatus;
  stage: JobStage;
  /** Overall progress 0–1, never goes backwards. */
  progress: number;
  /** Progress of the current stage 0–1. */
  stage_progress: number;
  message: string | null;
  filename: string;
  target_language: LanguageCode;
  source_language: string | null;
  rtl: boolean;
  duration_sec: number | null;
  width: number | null;
  height: number | null;
  speakers: number | null;
  warnings: string[];
  error: ApiErrorInfo | null;
  metrics: JobMetrics | null;
  created_at: string;
  updated_at: string;
  original_url: string;
  result_url: string | null;
  subtitles_vtt_url: string | null;
  subtitles_srt_url: string | null;
  transcript_url: string | null;
}

export interface TranscriptSegment {
  index: number;
  speaker: string | null;
  start: number;
  end: number;
  source_text: string;
  translated_text: string;
  dub_start: number;
  dub_end: number;
  /** |dub_start − start| in seconds. */
  start_offset: number;
  /** |dub_end − end| in seconds. */
  end_offset: number;
  tempo: number;
}

export interface Transcript {
  source_language: string | null;
  target_language: LanguageCode;
  rtl: boolean;
  segments: TranscriptSegment[];
}

export interface HealthLimits {
  max_upload_mb: number;
  max_duration_sec: number;
}

export interface Health {
  status: string;
  mock: boolean;
  providers: Record<string, string>;
  limits: HealthLimits;
}

export const DEFAULT_LIMITS: HealthLimits = { max_upload_mb: 500, max_duration_sec: 300 };

/* ------------------------------------------------------------------ */
/* Errors                                                              */
/* ------------------------------------------------------------------ */

/** The server answered with an error (`{"error": {"code", "message"}}`). */
export class ApiError extends Error {
  readonly code: string;
  readonly status: number;

  constructor(code: string, message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.code = code;
    this.status = status;
  }
}

/** The server could not be reached at all. */
export class NetworkError extends Error {
  constructor(message: string = networkErrorMessage()) {
    super(message);
    this.name = "NetworkError";
  }
}

/** The request was cancelled by us (upload "Cancel", page left). */
export class AbortedError extends Error {
  constructor() {
    super("The request was cancelled.");
    this.name = "AbortError";
  }
}

export function isAbortError(err: unknown): boolean {
  return (
    typeof err === "object" &&
    err !== null &&
    "name" in err &&
    (err as { name: unknown }).name === "AbortError"
  );
}

export const UNSUPPORTED_FILE_MESSAGE = "Unsupported file: please choose an MP4 or MOV video.";

export function fileTooLargeMessage(limits: HealthLimits = DEFAULT_LIMITS): string {
  return `File too large: the limit is ${formatMegabytes(limits.max_upload_mb)} MB.`;
}

export function videoTooLongMessage(limits: HealthLimits = DEFAULT_LIMITS): string {
  return `Video too long: the limit is ${formatLimitDuration(limits.max_duration_sec)}.`;
}

export function networkErrorMessage(): string {
  return `Can't reach the server at ${API_BASE}. Is the backend running?`;
}

/** Message shown when the server sent an error code without a usable message. */
export function fallbackMessage(code: string, limits: HealthLimits = DEFAULT_LIMITS): string {
  switch (code) {
    case "UNSUPPORTED_FILE":
      return UNSUPPORTED_FILE_MESSAGE;
    case "FILE_TOO_LARGE":
      return fileTooLargeMessage(limits);
    case "VIDEO_TOO_LONG":
      return videoTooLongMessage(limits);
    case "NO_AUDIO_TRACK":
      return "This video has no audio track, so there is nothing to dub.";
    case "UNSUPPORTED_LANGUAGE":
      return "That target language isn't supported. Choose Arabic, French, Russian, Spanish or English.";
    case "CONSENT_REQUIRED":
      return "Please confirm that you have permission to use the voice and face of everyone in the video.";
    case "JOB_NOT_FOUND":
      return "This job doesn't exist. The link may be wrong, or the job was removed.";
    case "RESULT_NOT_READY":
      return "The dubbed video isn't ready yet.";
    case "NO_SPEECH":
      return "No speech was found in the audio, so there is nothing to translate.";
    case "SAME_LANGUAGE":
      return "The video is already in the language you picked. Choose a different target language.";
    case "MISSING_API_KEY":
      return "The server is missing an API key for one of its processing services.";
    case "PROVIDER_ERROR":
      return "An external processing service failed. Please try again in a few minutes.";
    case "INTERNAL_ERROR":
      return "Something went wrong on the server. Please try again.";
    default:
      return "Something went wrong. Please try again.";
  }
}

/** Short, friendly heading for an error code. */
export function errorTitle(code: string | null | undefined): string {
  switch (code) {
    case "NO_SPEECH":
      return "No speech found";
    case "SAME_LANGUAGE":
      return "Already in that language";
    case "MISSING_API_KEY":
      return "Server not configured";
    case "PROVIDER_ERROR":
      return "A processing service failed";
    case "UNSUPPORTED_FILE":
      return "Unsupported file";
    case "FILE_TOO_LARGE":
      return "File too large";
    case "VIDEO_TOO_LONG":
      return "Video too long";
    case "NO_AUDIO_TRACK":
      return "No audio track";
    case "UNSUPPORTED_LANGUAGE":
      return "Language not supported";
    case "CONSENT_REQUIRED":
      return "Permission needed";
    case "JOB_NOT_FOUND":
      return "Job not found";
    case "RESULT_NOT_READY":
      return "Not ready yet";
    case "INTERNAL_ERROR":
      return "Something went wrong";
    default:
      return "Translation failed";
  }
}

function codeForStatus(status: number): string {
  switch (status) {
    case 404:
      return "JOB_NOT_FOUND";
    case 409:
      return "RESULT_NOT_READY";
    case 413:
      return "FILE_TOO_LARGE";
    case 415:
      return "UNSUPPORTED_FILE";
    default:
      return status >= 500 ? "INTERNAL_ERROR" : "REQUEST_FAILED";
  }
}

function readErrorInfo(body: unknown): ApiErrorInfo | null {
  if (typeof body !== "object" || body === null) return null;
  const record = body as Record<string, unknown>;
  const error = record.error;
  if (typeof error === "object" && error !== null) {
    const info = error as Record<string, unknown>;
    const code = typeof info.code === "string" ? info.code : "";
    const message = typeof info.message === "string" ? info.message : "";
    if (code !== "" || message !== "") return { code, message };
  }
  // FastAPI's own errors look like {"detail": "..."}.
  if (typeof record.detail === "string") return { code: "", message: record.detail };
  return null;
}

/** Builds an ApiError from an HTTP status and a (possibly empty or non-JSON) body. */
export function toApiError(status: number, body: unknown, limits: HealthLimits = DEFAULT_LIMITS): ApiError {
  const info = readErrorInfo(body);
  const code = info !== null && info.code !== "" ? info.code : codeForStatus(status);
  let message: string;
  if (info !== null && info.message.trim() !== "") {
    message = info.message;
  } else if (code === "REQUEST_FAILED") {
    message = `The server rejected the request (HTTP ${status}).`;
  } else {
    message = fallbackMessage(code, limits);
  }
  return new ApiError(code, message, status);
}

function unexpectedResponse(status: number): ApiError {
  return new ApiError("INTERNAL_ERROR", "The server sent a response this page doesn't understand.", status);
}

/* ------------------------------------------------------------------ */
/* Validation of response bodies                                       */
/* ------------------------------------------------------------------ */

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isJob(value: unknown): value is Job {
  return isRecord(value) && typeof value.id === "string" && typeof value.status === "string";
}

function isTranscript(value: unknown): value is Transcript {
  return isRecord(value) && Array.isArray(value.segments);
}

function isHealth(value: unknown): value is Health {
  return isRecord(value) && typeof value.status === "string";
}

function isLanguage(value: unknown): value is Language {
  return (
    isRecord(value) &&
    isLanguageCode(value.code) &&
    typeof value.name === "string" &&
    typeof value.native === "string" &&
    typeof value.rtl === "boolean"
  );
}

/* ------------------------------------------------------------------ */
/* Requests                                                            */
/* ------------------------------------------------------------------ */

function parseJson(text: string): unknown {
  if (text === "") return null;
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return null;
  }
}

async function requestJson(path: string, signal?: AbortSignal): Promise<{ status: number; body: unknown }> {
  let response: Response;
  try {
    response = await fetch(apiUrl(path), {
      method: "GET",
      headers: { Accept: "application/json" },
      cache: "no-store",
      signal,
    });
  } catch (err: unknown) {
    if (isAbortError(err)) throw err;
    throw new NetworkError();
  }

  let text = "";
  try {
    text = await response.text();
  } catch (err: unknown) {
    if (isAbortError(err)) throw err;
    throw new NetworkError();
  }

  const body = parseJson(text);
  if (!response.ok) throw toApiError(response.status, body);
  return { status: response.status, body };
}

export async function getHealth(signal?: AbortSignal): Promise<Health> {
  const { status, body } = await requestJson("/api/health", signal);
  if (!isHealth(body)) throw unexpectedResponse(status);
  return body;
}

export async function getLanguages(signal?: AbortSignal): Promise<Language[]> {
  const { status, body } = await requestJson("/api/languages", signal);
  if (!Array.isArray(body)) throw unexpectedResponse(status);
  return body.filter(isLanguage);
}

export async function getJob(id: string, signal?: AbortSignal): Promise<Job> {
  const { status, body } = await requestJson(jobPath(id), signal);
  if (!isJob(body)) throw unexpectedResponse(status);
  return body;
}

/** `path` is the Job's `transcript_url` (or `/api/jobs/{id}/transcript`). */
export async function getTranscript(path: string, signal?: AbortSignal): Promise<Transcript> {
  const { status, body } = await requestJson(path, signal);
  if (!isTranscript(body)) throw unexpectedResponse(status);
  return body;
}

/* ------------------------------------------------------------------ */
/* Upload (XMLHttpRequest, so the page can show upload progress)       */
/* ------------------------------------------------------------------ */

export interface UploadRequest {
  file: File;
  targetLanguage: LanguageCode;
  consent: boolean;
  /** Embed a soft subtitle track and produce .vtt/.srt (default true). */
  subtitles?: boolean;
  /** Also draw subtitles into the picture (default false). */
  burnSubtitles?: boolean;
  /** Used for fallback messages. */
  limits?: HealthLimits;
  /** Fraction of the file sent, 0–1. */
  onProgress?: (fraction: number) => void;
  /** Called once every byte has been sent (the server is now validating). */
  onUploaded?: () => void;
}

export interface UploadHandle {
  /** Resolves with the new Job (HTTP 201), rejects with ApiError, NetworkError or AbortedError. */
  promise: Promise<Job>;
  abort: () => void;
}

/** `POST /api/jobs` as multipart/form-data. */
export function uploadJob(request: UploadRequest): UploadHandle {
  const xhr = new XMLHttpRequest();
  const limits = request.limits ?? DEFAULT_LIMITS;

  const promise = new Promise<Job>((resolve, reject) => {
    const form = new FormData();
    form.append("file", request.file, request.file.name);
    form.append("target_language", request.targetLanguage);
    form.append("consent", request.consent ? "true" : "false");
    form.append("subtitles", request.subtitles === false ? "false" : "true");
    form.append("burn_subtitles", request.burnSubtitles === true ? "true" : "false");

    xhr.open("POST", apiUrl("/api/jobs"));
    xhr.setRequestHeader("Accept", "application/json");

    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) {
        request.onProgress?.(Math.min(1, event.loaded / event.total));
      }
    };
    xhr.upload.onload = () => {
      request.onProgress?.(1);
      request.onUploaded?.();
    };

    xhr.onload = () => {
      const body = parseJson(xhr.responseText);
      if (xhr.status >= 200 && xhr.status < 300) {
        if (isJob(body)) resolve(body);
        else reject(unexpectedResponse(xhr.status));
        return;
      }
      reject(toApiError(xhr.status, body, limits));
    };

    xhr.onerror = () => {
      // A server that stops reading an oversized upload often just closes the connection,
      // which the browser reports as a network error.
      if (request.file.size > limits.max_upload_mb * 1024 * 1024) {
        reject(new ApiError("FILE_TOO_LARGE", fileTooLargeMessage(limits), 413));
        return;
      }
      reject(new NetworkError());
    };

    xhr.onabort = () => {
      reject(new AbortedError());
    };

    xhr.send(form);
  });

  return {
    promise,
    abort: () => {
      xhr.abort();
    },
  };
}
