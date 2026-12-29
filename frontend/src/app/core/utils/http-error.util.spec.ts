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
      error: { detail: [{ msg: 'bad' }] },
    });
    expect(extractHttpErrorMessage(nonStringDetail, 'Fallback')).toBe(nonStringDetail.message);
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
