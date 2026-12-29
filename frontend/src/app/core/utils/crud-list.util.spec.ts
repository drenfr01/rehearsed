import { ApplicationRef } from '@angular/core';
import { HttpErrorResponse, httpResource, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { MatSnackBar } from '@angular/material/snack-bar';
import { of, throwError } from 'rxjs';
import { createCrudList } from './crud-list.util';

interface TestItem {
  id: number;
  name: string;
}

describe('createCrudList', () => {
  let httpTesting: HttpTestingController;
  let snackBarSpy: jasmine.SpyObj<MatSnackBar>;

  beforeEach(() => {
    snackBarSpy = jasmine.createSpyObj<MatSnackBar>('MatSnackBar', ['open']);
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: MatSnackBar, useValue: snackBarSpy },
      ],
    });
    httpTesting = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    httpTesting.verify();
  });

  async function setup(initial: TestItem[] = [{ id: 1, name: 'One' }]) {
    const createSpy = jasmine
      .createSpy('create')
      .and.callFake((data: { name: string }) => of({ id: 2, name: data.name }));
    const updateSpy = jasmine
      .createSpy('update')
      .and.callFake((id: number, data: { name: string }) => of({ id, name: data.name }));
    const removeSpy = jasmine.createSpy('remove').and.returnValue(of({ message: 'deleted' }));

    const list = TestBed.runInInjectionContext(() => {
      const resource = httpResource<TestItem[]>(() => '/api/items', { defaultValue: [] });
      return createCrudList<TestItem, number, { name: string }, { name: string }>({
        resource,
        getId: (item) => item.id,
        entityLabel: 'Item',
        create: createSpy,
        update: updateSpy,
        remove: removeSpy,
      });
    });

    TestBed.tick();
    httpTesting.expectOne('/api/items').flush(initial);
    await TestBed.inject(ApplicationRef).whenStable();
    return { list, createSpy, updateSpy, removeSpy };
  }

  it('loads items, creates, updates, and removes entries with snackbars', async () => {
    const { list } = await setup();
    expect(list.items()).toEqual([{ id: 1, name: 'One' }]);

    const onCreated = jasmine.createSpy('onCreated');
    list.create({ name: 'Two' }, onCreated);
    expect(onCreated).toHaveBeenCalledWith({ id: 2, name: 'Two' });
    expect(list.items()).toEqual([
      { id: 1, name: 'One' },
      { id: 2, name: 'Two' },
    ]);
    expect(snackBarSpy.open).toHaveBeenCalledWith('Item created successfully', 'Close', {
      duration: 3000,
    });

    list.update(2, { name: 'Two Updated' });
    expect(list.items()).toEqual([
      { id: 1, name: 'One' },
      { id: 2, name: 'Two Updated' },
    ]);
    expect(snackBarSpy.open).toHaveBeenCalledWith('Item updated successfully', 'Close', {
      duration: 3000,
    });

    const confirmSpy = spyOn(window, 'confirm').and.returnValue(false);
    list.remove(1, 'Delete One?');
    expect(list.items().length).toBe(2);

    confirmSpy.and.returnValue(true);
    list.remove(1, 'Delete One?');
    expect(list.items()).toEqual([{ id: 2, name: 'Two Updated' }]);
    expect(snackBarSpy.open).toHaveBeenCalledWith('Item deleted successfully', 'Close', {
      duration: 3000,
    });
  });

  it('surfaces backend detail on action error and logs to console', async () => {
    const consoleSpy = spyOn(console, 'error');
    const { list, createSpy } = await setup();
    createSpy.and.returnValue(
      throwError(() => new HttpErrorResponse({ status: 400, error: { detail: 'Duplicate item' } })),
    );

    list.create({ name: 'Dup' });
    expect(consoleSpy).toHaveBeenCalled();
    expect(snackBarSpy.open).toHaveBeenCalledWith('Duplicate item', 'Close', { duration: 5000 });
    expect(list.items()).toEqual([{ id: 1, name: 'One' }]);
  });

  it('shows load error toast when resource fails to load', async () => {
    spyOn(console, 'error');
    TestBed.runInInjectionContext(() => {
      const resource = httpResource<TestItem[]>(() => '/api/items', { defaultValue: [] });
      return createCrudList<TestItem, number, { name: string }, { name: string }>({
        resource,
        getId: (item) => item.id,
        entityLabel: 'Item',
        create: () => of({ id: 2, name: 'Two' }),
        update: () => of({ id: 2, name: 'Two' }),
        remove: () => of({ message: 'deleted' }),
      });
    });

    TestBed.tick();
    httpTesting
      .expectOne('/api/items')
      .flush({ detail: 'boom' }, { status: 500, statusText: 'Server Error' });
    await TestBed.inject(ApplicationRef).whenStable();
    TestBed.tick();

    expect(snackBarSpy.open).toHaveBeenCalledWith('Failed to load items', 'Close', {
      duration: 3000,
    });
  });
});
