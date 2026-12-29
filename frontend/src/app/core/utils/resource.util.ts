import { HttpResourceRef } from '@angular/common/http';
import { effect, inject } from '@angular/core';
import { MatSnackBar } from '@angular/material/snack-bar';

export interface ResourceErrorEntry {
  readonly resource: Pick<HttpResourceRef<unknown>, 'error'>;
  readonly message: string;
}

/**
 * Safely read an `HttpResourceRef` value without throwing when the resource
 * is in the `'error'` state.
 */
export function safeResourceValue<T>(resource: HttpResourceRef<T>, fallback: T): T {
  return resource.hasValue() ? resource.value() : fallback;
}

/**
 * Optimistically update a resolved `HttpResourceRef`, or reload it when it
 * has no value (e.g. after an error state) instead of fabricating partial data.
 */
export function updateResourceValue<T>(
  resource: HttpResourceRef<T>,
  updater: (current: T) => T,
): void {
  if (resource.hasValue()) {
    resource.set(updater(resource.value()));
  } else {
    resource.reload();
  }
}

function collectNewResourceErrors(
  entries: readonly ResourceErrorEntry[],
  lastReported: WeakMap<Pick<HttpResourceRef<unknown>, 'error'>, unknown>,
): Array<{ message: string; error: unknown }> {
  const newErrors: Array<{ message: string; error: unknown }> = [];
  for (const { resource, message } of entries) {
    const err = resource.error();
    if (!err) {
      lastReported.delete(resource);
    } else if (lastReported.get(resource) !== err) {
      lastReported.set(resource, err);
      newErrors.push({ message, error: err });
    }
  }
  return newErrors;
}

/**
 * Watch multiple resources independently and invoke `onError` once per new
 * error reference per resource. Must be called inside an injection context.
 */
export function watchResourceErrors(
  entries: readonly ResourceErrorEntry[],
  onError: (message: string, error: unknown) => void,
): void {
  const lastReported = new WeakMap<Pick<HttpResourceRef<unknown>, 'error'>, unknown>();

  effect(() => {
    for (const { message, error } of collectNewResourceErrors(entries, lastReported)) {
      onError(message, error);
    }
  });
}

/**
 * Log every newly-errored resource and show one snackbar toast per distinct
 * message within a single reactive pass. Must be called inside an injection context.
 */
export function connectResourceErrorToasts(
  entries: readonly ResourceErrorEntry[],
  duration = 3000,
): void {
  const snackBar = inject(MatSnackBar);
  const lastReported = new WeakMap<Pick<HttpResourceRef<unknown>, 'error'>, unknown>();

  effect(() => {
    const messagesToShow = new Set<string>();
    for (const { message, error } of collectNewResourceErrors(entries, lastReported)) {
      console.error(message, error);
      messagesToShow.add(message);
    }
    for (const message of messagesToShow) {
      snackBar.open(message, 'Close', { duration });
    }
  });
}
