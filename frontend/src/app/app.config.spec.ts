import { TestBed } from '@angular/core/testing';
import { HttpClient, provideHttpClient, withInterceptors, withXhr } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { bearerTokenInterceptor, unauthorizedInterceptor } from './app.config';
import { AuthService } from './core/services/auth.service';

describe('HTTP interceptors (app.config)', () => {
  let http: HttpClient;
  let httpMock: HttpTestingController;
  let authServiceSpy: jasmine.SpyObj<AuthService>;

  beforeEach(() => {
    localStorage.clear();
    authServiceSpy = jasmine.createSpyObj<AuthService>('AuthService', ['logout']);

    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        provideHttpClient(
          withXhr(),
          withInterceptors([bearerTokenInterceptor, unauthorizedInterceptor]),
        ),
        provideHttpClientTesting(),
        { provide: AuthService, useValue: authServiceSpy },
      ],
    });

    http = TestBed.inject(HttpClient);
    httpMock = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    httpMock.verify();
    localStorage.clear();
  });

  describe('bearerTokenInterceptor', () => {
    it('attaches session token on standard API calls', () => {
      localStorage.setItem('token', 'sess-tok');

      http.get('/api/v1/scenario/get-all').subscribe();
      const req = httpMock.expectOne('/api/v1/scenario/get-all');
      expect(req.request.headers.get('Authorization')).toBe('Bearer sess-tok');
      req.flush([]);
    });

    it('prefers userToken over token when creating a session', () => {
      localStorage.setItem('userToken', 'user-tok');
      localStorage.setItem('token', 'sess-tok');

      http.post('/api/v1/auth/session', {}).subscribe();
      const req = httpMock.expectOne('/api/v1/auth/session');
      expect(req.request.headers.get('Authorization')).toBe('Bearer user-tok');
      req.flush({});
    });

    it('falls back to token on session creation when userToken is missing', () => {
      localStorage.setItem('token', 'sess-tok');

      http.post('/api/v1/auth/session', {}).subscribe();
      const req = httpMock.expectOne('/api/v1/auth/session');
      expect(req.request.headers.get('Authorization')).toBe('Bearer sess-tok');
      req.flush({});
    });

    it('omits Authorization header when unauthenticated', () => {
      http.get('/api/v1/scenario/get-all').subscribe();
      const req = httpMock.expectOne('/api/v1/scenario/get-all');
      expect(req.request.headers.has('Authorization')).toBeFalse();
      req.flush([]);
    });
  });

  describe('unauthorizedInterceptor', () => {
    it('logs out on 401 responses for protected endpoints', () => {
      http.get('/api/v1/scenario/get-all').subscribe({ error: () => {} });
      const req = httpMock.expectOne('/api/v1/scenario/get-all');
      req.flush({ detail: 'Unauthorized' }, { status: 401, statusText: 'Unauthorized' });

      expect(authServiceSpy.logout).toHaveBeenCalledTimes(1);
    });

    it('does not log out on 401 from login endpoint', () => {
      http.post('/api/v1/auth/login', {}).subscribe({ error: () => {} });
      const req = httpMock.expectOne('/api/v1/auth/login');
      req.flush({ detail: 'Bad credentials' }, { status: 401, statusText: 'Unauthorized' });

      expect(authServiceSpy.logout).not.toHaveBeenCalled();
    });

    it('does not log out on 403 or 500 errors', () => {
      http.get('/api/v1/admin/users').subscribe({ error: () => {} });
      httpMock
        .expectOne('/api/v1/admin/users')
        .flush({ detail: 'Forbidden' }, { status: 403, statusText: 'Forbidden' });

      http.get('/api/v1/scenario/get-all').subscribe({ error: () => {} });
      httpMock
        .expectOne('/api/v1/scenario/get-all')
        .flush({ detail: 'Error' }, { status: 500, statusText: 'Server Error' });

      expect(authServiceSpy.logout).not.toHaveBeenCalled();
    });
  });
});
