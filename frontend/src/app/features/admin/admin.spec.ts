import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { environment } from '../../../environments/environment';
import { Admin } from './admin';

describe('Admin', () => {
  let component: Admin;
  let fixture: ComponentFixture<Admin>;
  let httpTesting: HttpTestingController;
  const adminUrl = `${environment.baseUrl}/api/v1/admin`;

  const approvedUser = {
    id: 1,
    email: 'admin@example.com',
    is_admin: true,
    is_approved: true,
    created_at: '2026-01-01T00:00:00Z',
  };
  const pendingUser = {
    id: 2,
    email: 'pending@example.com',
    is_admin: false,
    is_approved: false,
    created_at: '2026-01-02T00:00:00Z',
  };

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [Admin],
      providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([])],
    }).compileComponents();

    httpTesting = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(Admin);
    component = fixture.componentInstance;
  });

  afterEach(() => {
    httpTesting.verify();
  });

  async function flushInit(users: unknown[] = [], pending: unknown[] = []) {
    fixture.detectChanges();
    httpTesting.expectOne(`${adminUrl}/users`).flush(users);
    httpTesting.expectOne(`${adminUrl}/users/pending`).flush(pending);
    await fixture.whenStable();
    fixture.detectChanges();
  }

  it('should create and load users and pending users', async () => {
    await flushInit([approvedUser], [pendingUser]);
    expect(component).toBeTruthy();
    expect(component.users()).toEqual([approvedUser]);
    expect(component.pendingUsers()).toEqual([pendingUser]);
    expect(component.isLoading()).toBeFalse();
    expect(component.isPendingLoading()).toBeFalse();
  });

  it('should update an existing user in place without duplicating when approved', async () => {
    await flushInit([approvedUser, pendingUser], [pendingUser]);

    component.approveUser(2, 'pending@example.com');
    const req = httpTesting.expectOne(`${adminUrl}/users/2/approve`);
    expect(req.request.method).toBe('POST');
    req.flush({ ...pendingUser, is_approved: true });

    expect(component.pendingUsers()).toEqual([]);
    expect(component.users()).toEqual([approvedUser, { ...pendingUser, is_approved: true }]);
  });

  it('should append approved user when not yet present in users list', async () => {
    await flushInit([approvedUser], [pendingUser]);

    component.approveUser(2, 'pending@example.com');
    httpTesting
      .expectOne(`${adminUrl}/users/2/approve`)
      .flush({ ...pendingUser, is_approved: true });

    expect(component.pendingUsers()).toEqual([]);
    expect(component.users()).toEqual([approvedUser, { ...pendingUser, is_approved: true }]);
  });

  it('should remove rejected pending user from both pendingUsers and users lists', async () => {
    spyOn(window, 'confirm').and.returnValue(true);
    await flushInit([approvedUser, pendingUser], [pendingUser]);

    component.rejectUser(2, 'pending@example.com');
    const req = httpTesting.expectOne(`${adminUrl}/users/2/reject`);
    expect(req.request.method).toBe('POST');
    req.flush({ message: 'User rejected' });

    expect(component.pendingUsers()).toEqual([]);
    expect(component.users()).toEqual([approvedUser]);
  });

  it('should handle load errors safely without throwing from resource.value()', async () => {
    fixture.detectChanges();
    httpTesting
      .expectOne(`${adminUrl}/users`)
      .flush({ detail: 'Server error' }, { status: 500, statusText: 'Server Error' });
    httpTesting
      .expectOne(`${adminUrl}/users/pending`)
      .flush({ detail: 'Server error' }, { status: 500, statusText: 'Server Error' });
    await fixture.whenStable();
    fixture.detectChanges();

    expect(component.users()).toEqual([]);
    expect(component.pendingUsers()).toEqual([]);
    expect(component.isLoading()).toBeFalse();
    expect(component.isPendingLoading()).toBeFalse();
  });
});
