import { HttpErrorResponse } from '@angular/common/http';
import { extractHttpErrorMessage } from './http-error.util';

describe('extractHttpErrorMessage', () => {
  it('returns backend detail string from HttpErrorResponse', () => {
    const error = new HttpErrorResponse({
      status: 401,
      error: { detail: 'Incorrect email or password' },
    });
    expect(extractHttpErrorMessage(error, 'Fallback')).toBe('Incorrect email or password');
  });

  it('extracts FastAPI validation array detail messages', () => {
    const validationError = new HttpErrorResponse({
      status: 422,
      statusText: 'Unprocessable Entity',
      error: { detail: [{ msg: 'bad' }, { msg: 'required' }] },
    });
    expect(extractHttpErrorMessage(validationError, 'Fallback')).toBe('bad; required');
  });

  it('falls back to HttpErrorResponse.message when detail is absent or non-string', () => {
    const missingDetail = new HttpErrorResponse({
      status: 500,
      statusText: 'Server Error',
      error: {},
    });
    expect(extractHttpErrorMessage(missingDetail, 'Fallback')).toBe(missingDetail.message);

    const nonStringDetail = new HttpErrorResponse({
      status: 422,
      statusText: 'Unprocessable Entity',
      error: { detail: 123 },
    });
    expect(extractHttpErrorMessage(nonStringDetail, 'Fallback')).toBe(nonStringDetail.message);
  });

  it('unwraps HttpErrorResponse from Error.cause (httpResource errors)', () => {
    const wrapped = new Error('Resource error', {
      cause: new HttpErrorResponse({
        status: 400,
        error: { detail: 'Bad input' },
      }),
    });
    expect(extractHttpErrorMessage(wrapped, 'Fallback')).toBe('Bad input');
  });

  it('returns Error.message for plain Error instances', () => {
    expect(extractHttpErrorMessage(new Error('Invalid credentials'), 'Fallback')).toBe(
      'Invalid credentials',
    );
  });

  it('returns fallback for unknown non-Error values', () => {
    expect(extractHttpErrorMessage('boom', 'Fallback')).toBe('Fallback');
    expect(extractHttpErrorMessage(null, 'Fallback')).toBe('Fallback');
  });
});
