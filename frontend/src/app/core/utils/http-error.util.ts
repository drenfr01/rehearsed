import { HttpErrorResponse } from '@angular/common/http';

function extractDetailString(payload: unknown): string | null {
  if (!payload || typeof payload !== 'object') {
    return null;
  }
  const detail = (payload as { detail?: unknown }).detail;
  if (typeof detail === 'string' && detail.trim().length > 0) {
    return detail;
  }
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) =>
        item && typeof item === 'object' && typeof (item as { msg?: unknown }).msg === 'string'
          ? (item as { msg: string }).msg.trim()
          : '',
      )
      .filter((msg) => msg.length > 0);
    if (messages.length > 0) {
      return messages.join('; ');
    }
  }
  return null;
}

/**
 * Extract a user-facing error message from a raw JSON response body string.
 */
export function extractErrorDetailFromText(bodyText: string): string {
  if (!bodyText) return '';
  try {
    return extractDetailString(JSON.parse(bodyText)) ?? '';
  } catch {
    return '';
  }
}

/**
 * Extract a user-facing error message, preferring a backend string or FastAPI
 * validation-array `detail` field on `HttpErrorResponse` payloads.
 */
export function extractHttpErrorMessage(err: unknown, fallback: string): string {
  if (err instanceof HttpErrorResponse) {
    return extractDetailString(err.error) ?? (err.message || fallback);
  }
  if (err instanceof Error) {
    if (err.cause instanceof HttpErrorResponse) {
      return extractHttpErrorMessage(err.cause, fallback);
    }
    if (err.message.trim().length > 0) {
      return err.message;
    }
  }
  return fallback;
}
