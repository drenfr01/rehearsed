import {
  ApplicationConfig,
  Injector,
  inject,
  provideBrowserGlobalErrorListeners,
} from '@angular/core';
import { provideRouter } from '@angular/router';
import { SSE_AUTH_CONFIG } from '@core/services/sse-client.service';
import { readStorageString } from '@core/utils/chat-graph.util';
import { routes } from './app.routes';
import {
  HttpErrorResponse,
  HttpEvent,
  HttpHandlerFn,
  HttpRequest,
  provideHttpClient,
  withInterceptors,
} from '@angular/common/http';
import { Observable, tap } from 'rxjs';
import { AuthService } from './core/services/auth.service';

export function bearerTokenInterceptor(
  request: HttpRequest<unknown>,
  next: HttpHandlerFn,
): Observable<HttpEvent<unknown>> {
  const isSessionCreation =
    request.url.includes('/api/v1/auth/session') && request.method === 'POST';
  const token = isSessionCreation
    ? (localStorage.getItem('userToken') ?? localStorage.getItem('token'))
    : localStorage.getItem('token');

  if (token) {
    request = request.clone({
      setHeaders: { Authorization: `Bearer ${token}` },
    });
  }
  return next(request);
}

export function unauthorizedInterceptor(
  request: HttpRequest<unknown>,
  next: HttpHandlerFn,
): Observable<HttpEvent<unknown>> {
  const authService = inject(AuthService);
  const isLoginRequest = request.url.includes('/api/v1/auth/login');

  return next(request).pipe(
    tap({
      error: (event) => {
        if (event instanceof HttpErrorResponse && event.status === 401 && !isLoginRequest) {
          authService.logout();
        }
      },
    }),
  );
}

export const appConfig: ApplicationConfig = {
  providers: [
    provideBrowserGlobalErrorListeners(),
    provideRouter(routes),
    provideHttpClient(withInterceptors([bearerTokenInterceptor, unauthorizedInterceptor])),
    {
      provide: SSE_AUTH_CONFIG,
      useFactory: () => {
        const injector = inject(Injector);
        return {
          getToken: () => readStorageString('token'),
          onUnauthorized: () => injector.get(AuthService).logout(),
        };
      },
    },
  ],
};
