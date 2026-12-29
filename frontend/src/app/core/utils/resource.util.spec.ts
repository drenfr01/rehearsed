import { ApplicationRef, signal } from '@angular/core';
import { httpResource, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { MatSnackBar } from '@angular/material/snack-bar';
import {
  connectResourceErrorToasts,
  safeResourceValue,
  updateResourceValue,
  watchResourceErrors,
} from './resource.util';

describe('resource utils', () => {
  let httpTesting: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    httpTesting = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    httpTesting.verify();
  });

  it('returns resolved value when resource has a value', async () => {
    const res = TestBed.runInInjectionContext(() =>
      httpResource<string[]>(() => '/api/items', { defaultValue: [] }),
    );
    TestBed.tick();

    const req = httpTesting.expectOne('/api/items');
    req.flush(['a', 'b']);
    await TestBed.inject(ApplicationRef).whenStable();

    expect(safeResourceValue(res, [])).toEqual(['a', 'b']);
  });

  it('returns fallback without throwing when resource is in error state', async () => {
    const res = TestBed.runInInjectionContext(() =>
      httpResource<string[]>(() => '/api/items', { defaultValue: [] }),
    );
    TestBed.tick();

    const req = httpTesting.expectOne('/api/items');
    req.flush({ detail: 'boom' }, { status: 500, statusText: 'Server Error' });
    await TestBed.inject(ApplicationRef).whenStable();

    expect(res.status()).toBe('error');
    expect(safeResourceValue(res, ['fallback'])).toEqual(['fallback']);
  });

  it('updates resolved resource value via updateResourceValue', async () => {
    const res = TestBed.runInInjectionContext(() =>
      httpResource<string[]>(() => '/api/items', { defaultValue: [] }),
    );
    TestBed.tick();

    httpTesting.expectOne('/api/items').flush(['a']);
    await TestBed.inject(ApplicationRef).whenStable();

    updateResourceValue(res, (items) => [...items, 'b']);
    expect(res.value()).toEqual(['a', 'b']);
  });

  it('reloads instead of fabricating state when updateResourceValue is called on errored resource', async () => {
    const res = TestBed.runInInjectionContext(() =>
      httpResource<string[]>(() => '/api/items', { defaultValue: [] }),
    );
    TestBed.tick();

    httpTesting
      .expectOne('/api/items')
      .flush({ detail: 'boom' }, { status: 500, statusText: 'Server Error' });
    await TestBed.inject(ApplicationRef).whenStable();

    expect(res.status()).toBe('error');
    updateResourceValue(res, (items) => [...items, 'recovered']);
    TestBed.tick();

    const reloadReq = httpTesting.expectOne('/api/items');
    reloadReq.flush(['server-a', 'server-b']);
    await TestBed.inject(ApplicationRef).whenStable();

    expect(res.value()).toEqual(['server-a', 'server-b']);
  });

  describe('watchResourceErrors', () => {
    it('reports errors independently per resource and re-reports after recovery', () => {
      const errA = signal<Error | undefined>(undefined);
      const errB = signal<Error | undefined>(undefined);
      const reported: Array<{ message: string; error: unknown }> = [];

      TestBed.runInInjectionContext(() => {
        watchResourceErrors(
          [
            { resource: { error: errA }, message: 'A failed' },
            { resource: { error: errB }, message: 'B failed' },
          ],
          (message, error) => reported.push({ message, error }),
        );
      });

      const firstErrA = new Error('boom A1');
      errA.set(firstErrA);
      TestBed.tick();
      expect(reported).toEqual([{ message: 'A failed', error: firstErrA }]);

      // Same error reference does not re-fire; new error on B still fires
      const firstErrB = new Error('boom B1');
      errB.set(firstErrB);
      TestBed.tick();
      expect(reported).toEqual([
        { message: 'A failed', error: firstErrA },
        { message: 'B failed', error: firstErrB },
      ]);

      // Recover A then fail A again
      errA.set(undefined);
      TestBed.tick();
      const secondErrA = new Error('boom A2');
      errA.set(secondErrA);
      TestBed.tick();
      expect(reported).toEqual([
        { message: 'A failed', error: firstErrA },
        { message: 'B failed', error: firstErrB },
        { message: 'A failed', error: secondErrA },
      ]);
    });
  });

  describe('connectResourceErrorToasts', () => {
    it('dedupes snackbar toasts per message in a single pass while logging every error', () => {
      const snackBar = TestBed.inject(MatSnackBar);
      const openSpy = spyOn(snackBar, 'open');
      const consoleSpy = spyOn(console, 'error');

      const errA = signal<Error | undefined>(undefined);
      const errB = signal<Error | undefined>(undefined);

      TestBed.runInInjectionContext(() => {
        connectResourceErrorToasts([
          { resource: { error: errA }, message: 'Failed to load data' },
          { resource: { error: errB }, message: 'Failed to load data' },
        ]);
      });

      const e1 = new Error('err1');
      const e2 = new Error('err2');
      errA.set(e1);
      errB.set(e2);
      TestBed.tick();

      expect(consoleSpy).toHaveBeenCalledTimes(2);
      expect(consoleSpy).toHaveBeenCalledWith('Failed to load data', e1);
      expect(consoleSpy).toHaveBeenCalledWith('Failed to load data', e2);
      expect(openSpy).toHaveBeenCalledTimes(1);
      expect(openSpy).toHaveBeenCalledWith('Failed to load data', 'Close', { duration: 3000 });
    });
  });
});
