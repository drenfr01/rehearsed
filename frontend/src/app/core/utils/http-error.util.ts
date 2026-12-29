import { HttpErrorResponse } from '@angular/common/http';

/**
 * Extract a user-facing error message, preferring a backend string `detail`
 * field on `HttpErrorResponse` payloads over Angular's generic HTTP message.
 */
export function extractHttpErrorMessage(err: unknown, fallback: string): string {
  if (err instanceof HttpErrorResponse) {
    const detail = (err.error as { detail?: unknown } | null)?.detail;
    if (typeof detail === 'string' && detail.trim().length > 0) {
      return detail;
    }
    return err.message || fallback;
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
