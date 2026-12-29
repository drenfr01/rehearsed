import { ApplicationRef } from '@angular/core';
import { httpResource, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { safeResourceValue, updateResourceValue } from './resource.util';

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

    updateResourceValue(res, [], (items) => [...items, 'b']);
    expect(res.value()).toEqual(['a', 'b']);
  });

  it('updates errored resource safely starting from fallback via updateResourceValue', async () => {
    const res = TestBed.runInInjectionContext(() =>
      httpResource<string[]>(() => '/api/items', { defaultValue: [] }),
    );
    TestBed.tick();

    httpTesting
      .expectOne('/api/items')
      .flush({ detail: 'boom' }, { status: 500, statusText: 'Server Error' });
    await TestBed.inject(ApplicationRef).whenStable();

    expect(res.status()).toBe('error');
    updateResourceValue(res, [], (items) => [...items, 'recovered']);
    expect(res.value()).toEqual(['recovered']);
  });
});
