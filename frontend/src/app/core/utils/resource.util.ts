import { HttpResourceRef } from '@angular/common/http';

/**
 * Safely read an `HttpResourceRef` value without throwing when the resource
 * is in the `'error'` state.
 */
export function safeResourceValue<T>(resource: HttpResourceRef<T>, fallback: T): T {
  return resource.hasValue() ? resource.value() : fallback;
}

/**
 * Update an `HttpResourceRef` value optimistically, starting from `fallback`
 * if the resource currently has no value (e.g. after an error state).
 */
export function updateResourceValue<T>(
  resource: HttpResourceRef<T>,
  fallback: T,
  updater: (current: T) => T,
): void {
  resource.set(updater(safeResourceValue(resource, fallback)));
}
