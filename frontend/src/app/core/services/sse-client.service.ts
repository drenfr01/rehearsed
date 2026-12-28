import { Injectable, InjectionToken, Injector, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { AuthService } from './auth.service';
import { PcmAudioPlayerService } from './pcm-audio-player.service';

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

function parseSseBlock(rawBlock: string): SseEvent | null {
  const lines = rawBlock.split(/\r?\n/);
  let eventName = 'message';
  const dataLines: string[] = [];

  for (const line of lines) {
    if (!line || line.startsWith(':')) {
      continue;
    }
    if (line.startsWith('event:')) {
      eventName = line.slice(6).trim();
    } else if (line.startsWith('data:')) {
      dataLines.push(line.slice(5).trim());
    }
  }

  if (dataLines.length === 0) {
    return null;
  }

  const joined = dataLines.join('\n');
  try {
    return { event: eventName, data: JSON.parse(joined) as Record<string, unknown> };
  } catch {
    return { event: eventName, data: { raw: joined } };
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
  if (!bodyText) return { message: '' };
  try {
    const parsed = JSON.parse(bodyText) as { detail?: unknown };
    if (typeof parsed.detail === 'string') {
      return { message: parsed.detail, detail: parsed.detail };
    }
    if (parsed.detail && typeof parsed.detail === 'object') {
      const nested = parsed.detail as { message?: unknown };
      return {
        message: typeof nested.message === 'string' ? nested.message : '',
        detail: parsed.detail,
      };
    }
    return { message: '' };
  } catch {
    return { message: '' };
  }
}

@Injectable({
  providedIn: 'root',
})
export class SseClient {
  private readonly fetchFn = inject(FETCH_FN);
  private readonly injector = inject(Injector);
  private readonly pcmPlayer = inject(PcmAudioPlayerService);

  postStream<TBody>(url: string, body: TBody): Observable<SseEvent> {
    return new Observable<SseEvent>((subscriber) => {
      const controller = new AbortController();

      void this.consumeStream(url, body, controller.signal, subscriber);

      return () => {
        controller.abort();
      };
    });
  }

  unlockAudioPlayback(): void {
    this.pcmPlayer.unlock();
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
        const error = await this.mapHttpError(response);
        subscriber.error(error);
        return;
      }

      if (!response.body) {
        subscriber.error(new Error('Streaming response body is unavailable.'));
        return;
      }

      await this.readResponseBody(response.body, signal, subscriber);
      subscriber.complete();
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
    const token = localStorage.getItem('token');
    if (token) {
      headers['Authorization'] = `Bearer ${token}`;
    }
    return headers;
  }

  private async mapHttpError(response: Response): Promise<SseHttpError> {
    const { message, detail } = extractErrorPayload(await response.text());
    switch (response.status) {
      case 401:
        this.injector.get(AuthService).logout();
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
        if (done) {
          break;
        }
        buffer += decoder.decode(value, { stream: true });
        const extracted = extractSseBlocks(buffer, false);
        buffer = extracted.remainder;
        for (const event of extracted.events) {
          subscriber.next(event);
        }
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
