import { HttpResourceRef } from '@angular/common/http';
import { computed, DestroyRef, inject, Signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatSnackBar } from '@angular/material/snack-bar';
import { Observable } from 'rxjs';
import { extractHttpErrorMessage } from './http-error.util';
import {
  connectResourceErrorToasts,
  ResourceErrorEntry,
  safeResourceValue,
  updateResourceValue,
} from './resource.util';

export interface CrudListConfig<TItem, TId, TCreate, TUpdate> {
  readonly resource: HttpResourceRef<TItem[]>;
  readonly getId: (item: TItem) => TId;
  readonly entityLabel: string;
  readonly loadErrorMessage?: string;
  readonly extraErrorWatchers?: readonly ResourceErrorEntry[];
  readonly create: (data: TCreate) => Observable<TItem>;
  readonly update: (id: TId, data: TUpdate) => Observable<TItem>;
  readonly remove: (id: TId) => Observable<unknown>;
}

interface CrudActionOptions<TResult> {
  readonly successMessage: string;
  readonly errorFallback: string;
  readonly onSuccess: (result: TResult) => void;
}

export interface CrudListController<TItem, TId, TCreate, TUpdate> {
  readonly items: Signal<TItem[]>;
  readonly isLoading: Signal<boolean>;
  readonly runAction: <TResult>(
    request$: Observable<TResult>,
    opts: CrudActionOptions<TResult>,
  ) => void;
  readonly create: (data: TCreate, onSuccess?: (created: TItem) => void) => void;
  readonly update: (id: TId, data: TUpdate, onSuccess?: (updated: TItem) => void) => void;
  readonly remove: (id: TId, confirmMessage: string, onSuccess?: () => void) => void;
}

/**
 * Create a reusable reactive CRUD list controller backed by an `httpResource`.
 * Must be called inside an injection context.
 */
export function createCrudList<TItem, TId, TCreate, TUpdate>(
  config: CrudListConfig<TItem, TId, TCreate, TUpdate>,
): CrudListController<TItem, TId, TCreate, TUpdate> {
  const destroyRef = inject(DestroyRef);
  const snackBar = inject(MatSnackBar);
  const lowerLabel = config.entityLabel.toLowerCase();
  const loadErrorMessage = config.loadErrorMessage ?? `Failed to load ${lowerLabel}s`;

  connectResourceErrorToasts([
    { resource: config.resource, message: loadErrorMessage },
    ...(config.extraErrorWatchers ?? []),
  ]);

  const items = computed(() => safeResourceValue(config.resource, []));

  function runAction<TResult>(
    request$: Observable<TResult>,
    opts: CrudActionOptions<TResult>,
  ): void {
    request$.pipe(takeUntilDestroyed(destroyRef)).subscribe({
      next: (result) => {
        opts.onSuccess(result);
        snackBar.open(opts.successMessage, 'Close', { duration: 3000 });
      },
      error: (error: unknown) => {
        console.error(opts.errorFallback, error);
        snackBar.open(extractHttpErrorMessage(error, opts.errorFallback), 'Close', {
          duration: 5000,
        });
      },
    });
  }

  function create(data: TCreate, onSuccess?: (created: TItem) => void): void {
    runAction(config.create(data), {
      successMessage: `${config.entityLabel} created successfully`,
      errorFallback: `Failed to create ${lowerLabel}`,
      onSuccess: (created) => {
        updateResourceValue(config.resource, (list) => [...list, created]);
        onSuccess?.(created);
      },
    });
  }

  function update(id: TId, data: TUpdate, onSuccess?: (updated: TItem) => void): void {
    runAction(config.update(id, data), {
      successMessage: `${config.entityLabel} updated successfully`,
      errorFallback: `Failed to update ${lowerLabel}`,
      onSuccess: (updated) => {
        updateResourceValue(config.resource, (list) =>
          list.map((item) => (config.getId(item) === id ? updated : item)),
        );
        onSuccess?.(updated);
      },
    });
  }

  function remove(id: TId, confirmMessage: string, onSuccess?: () => void): void {
    if (!confirm(confirmMessage)) return;
    runAction(config.remove(id), {
      successMessage: `${config.entityLabel} deleted successfully`,
      errorFallback: `Failed to delete ${lowerLabel}`,
      onSuccess: () => {
        updateResourceValue(config.resource, (list) =>
          list.filter((item) => config.getId(item) !== id),
        );
        onSuccess?.();
      },
    });
  }

  return {
    items,
    isLoading: config.resource.isLoading,
    runAction,
    create,
    update,
    remove,
  };
}
