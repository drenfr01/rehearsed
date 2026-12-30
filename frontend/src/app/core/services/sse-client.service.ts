import { Injectable, InjectionToken, inject } from '@angular/core';
import { readStorageString } from '@core/utils/chat-graph.util';
import { extractErrorDetailFromText } from '@core/utils/http-error.util';
import { Observable } from 'rxjs';

export interface SseEvent<T = Record<string, unknown>> {
  event: string;
  data: T;
}

export class SseHttpError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly detail?: unknown,
  ) {
    super(message);
    this.name = 'SseHttpError';
  }
}

export interface SseAuthConfig {
  getToken: () => string | null;
  onUnauthorized: () => void;
}

export const SSE_AUTH_CONFIG = new InjectionToken<SseAuthConfig>('SSE_AUTH_CONFIG', {
  providedIn: 'root',
  factory: () => ({
    getToken: () => readStorageString('token'),
    onUnauthorized: () => undefined,
  }),
});

export const FETCH_FN = new InjectionToken<typeof fetch>('FETCH_FN', {
  providedIn: 'root',
  factory:
    () =>
    (...args: Parameters<typeof fetch>) =>
      globalThis.fetch(...args),
});

interface ParsedBlockResult {
  events: SseEvent[];
  remainder: string;
}

function stripSingleLeadingSpace(value: string): string {
  return value.startsWith(' ') ? value.slice(1) : value;
}

function parseSseBlock(rawBlock: string): SseEvent | null {
  const lines = rawBlock.split(/\r?\n/);
  let eventName = 'message';
  const dataLines: string[] = [];

  for (const line of lines) {
    if (!line || line.startsWith(':')) {
      continue;
    }
    if (line.startsWith('event:')) {
      eventName = stripSingleLeadingSpace(line.slice(6));
    } else if (line.startsWith('data:')) {
      // Per WHATWG EventSource spec, strip only a single optional leading space.
      dataLines.push(stripSingleLeadingSpace(line.slice(5)));
    }
  }

  if (dataLines.length === 0) {
    return null;
  }

  const joined = dataLines.join('\n');
  try {
    return { event: eventName, data: JSON.parse(joined) as Record<string, unknown> };
  } catch (err) {
    console.warn('Failed to parse SSE JSON payload:', err);
    return null;
  }
}

function extractSseBlocks(buffer: string, flush: boolean): ParsedBlockResult {
  const parts = buffer.split(/\r?\n\r?\n/);
  const remainder = flush ? '' : (parts.pop() ?? '');
  const events: SseEvent[] = [];

  for (const part of parts) {
    const parsed = parseSseBlock(part);
    if (parsed) {
      events.push(parsed);
    }
  }

  return { events, remainder };
}

function extractErrorPayload(bodyText: string): { message: string; detail?: unknown } {
  const message = extractErrorDetailFromText(bodyText);
  if (!bodyText) return { message: '' };
  try {
    const parsed = JSON.parse(bodyText) as { detail?: unknown };
    if (parsed.detail && typeof parsed.detail === 'object' && !Array.isArray(parsed.detail)) {
      const nested = parsed.detail as { message?: unknown };
      return {
        message: typeof nested.message === 'string' ? nested.message : message,
        detail: parsed.detail,
      };
    }
    return { message, detail: parsed.detail };
  } catch {
    return { message };
  }
}
@Injectable({
  providedIn: 'root',
})
export class SseClient {
  private readonly fetchFn = inject(FETCH_FN);
  private readonly authConfig = inject(SSE_AUTH_CONFIG);

  postStream<TBody>(url: string, body: TBody): Observable<SseEvent> {
    return new Observable<SseEvent>((subscriber) => {
      const controller = new AbortController();
      void this.consumeStream(url, body, controller.signal, subscriber);
      return () => {
        controller.abort();
      };
    });
  }

  private async consumeStream<TBody>(
    url: string,
    body: TBody,
    signal: AbortSignal,
    subscriber: {
      next: (value: SseEvent) => void;
      error: (err: unknown) => void;
      complete: () => void;
    },
  ): Promise<void> {
    try {
      const response = await this.fetchFn(url, {
        method: 'POST',
        headers: this.buildHeaders(),
        body: JSON.stringify(body),
        signal,
      });

      if (!response.ok) {
        subscriber.error(await this.mapHttpError(response));
        return;
      }

      if (!response.body) {
        subscriber.error(new Error('Streaming response body is unavailable.'));
        return;
      }

      await this.readResponseBody(response.body, signal, subscriber);
      if (!signal.aborted) {
        subscriber.complete();
      }
    } catch (err: unknown) {
      if (signal.aborted || (err instanceof DOMException && err.name === 'AbortError')) {
        return;
      }
      subscriber.error(err);
    }
  }

  private buildHeaders(): Record<string, string> {
    const headers: Record<string, string> = {
      Accept: 'text/event-stream',
      'Content-Type': 'application/json',
    };
    const token = this.authConfig.getToken();
    if (token) {
      headers['Authorization'] = `Bearer ${token}`;
    }
    return headers;
  }

  private async mapHttpError(response: Response): Promise<SseHttpError> {
    const { message, detail } = extractErrorPayload(await response.text());
    switch (response.status) {
      case 401:
        this.authConfig.onUnauthorized();
        return new SseHttpError(401, 'Session expired. Please sign in again.', detail);
      case 403:
        return new SseHttpError(403, 'Access denied to this classroom session.', detail);
      case 409:
        return new SseHttpError(409, message || 'Turn conflict. Please retry.', detail);
      case 429:
        return new SseHttpError(
          429,
          'Too many requests. Please wait a moment and try again.',
          detail,
        );
      default:
        return new SseHttpError(response.status, message || 'Stream request failed.', detail);
    }
  }

  private async readResponseBody(
    body: ReadableStream<Uint8Array>,
    signal: AbortSignal,
    subscriber: { next: (value: SseEvent) => void },
  ): Promise<void> {
    const reader = body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buffer = '';

    try {
      while (!signal.aborted) {
        const { done, value } = await reader.read();
        if (done || signal.aborted) {
          break;
        }
        buffer += decoder.decode(value, { stream: true });
        const extracted = extractSseBlocks(buffer, false);
        buffer = extracted.remainder;
        for (const event of extracted.events) {
          subscriber.next(event);
        }
      }

      if (signal.aborted) {
        void reader.cancel().catch(() => undefined);
        return;
      }

      buffer += decoder.decode();
      const flushed = extractSseBlocks(buffer, true);
      for (const event of flushed.events) {
        subscriber.next(event);
      }
    } finally {
      reader.releaseLock();
    }
  }
}
