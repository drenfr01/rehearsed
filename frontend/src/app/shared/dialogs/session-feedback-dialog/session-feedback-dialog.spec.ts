import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { provideRouter, Router } from '@angular/router';
import { pdfDeps } from '../../../core/utils/pdf-download.util';
import { SessionFeedbackDialog, SessionFeedbackDialogData } from './session-feedback-dialog';

describe('SessionFeedbackDialog', () => {
  let component: SessionFeedbackDialog;
  let fixture: ComponentFixture<SessionFeedbackDialog>;
  let dialogRefSpy: jasmine.SpyObj<MatDialogRef<SessionFeedbackDialog>>;
  let router: Router;
  let onBeforeNavigateSpy: jasmine.Spy;

  const createDialog = async (overrides: Partial<SessionFeedbackDialogData> = {}) => {
    onBeforeNavigateSpy = jasmine.createSpy('onBeforeNavigate');
    dialogRefSpy = jasmine.createSpyObj('MatDialogRef', ['close']);

    const data: SessionFeedbackDialogData = {
      feedback: 'Great session!',
      newSessionRoute: '/app/scenario-selection',
      onBeforeNavigate: onBeforeNavigateSpy,
      ...overrides,
    };

    await TestBed.configureTestingModule({
      imports: [SessionFeedbackDialog],
      providers: [
        provideRouter([]),
        { provide: MatDialogRef, useValue: dialogRefSpy },
        { provide: MAT_DIALOG_DATA, useValue: data },
      ],
    }).compileComponents();

    router = TestBed.inject(Router);
    spyOn(router, 'navigate');

    fixture = TestBed.createComponent(SessionFeedbackDialog);
    component = fixture.componentInstance;
    fixture.detectChanges();
  };

  it('calls onBeforeNavigate, closes dialog, and navigates to configured newSessionRoute', async () => {
    await createDialog({ newSessionRoute: '/app/one-on-one-setup' });

    component.onNewSession();
    expect(onBeforeNavigateSpy).toHaveBeenCalledTimes(1);
    expect(dialogRefSpy.close).toHaveBeenCalled();
    expect(router.navigate).toHaveBeenCalledWith(['/app/one-on-one-setup']);
  });

  it('calls onBeforeNavigate, closes dialog, and navigates home onReturnHome', async () => {
    await createDialog();

    component.onReturnHome();
    expect(onBeforeNavigateSpy).toHaveBeenCalledTimes(1);
    expect(dialogRefSpy.close).toHaveBeenCalled();
    expect(router.navigate).toHaveBeenCalledWith(['/app']);
  });

  it('handles missing onBeforeNavigate callback cleanly', async () => {
    await createDialog({ onBeforeNavigate: undefined });

    component.onNewSession();
    expect(dialogRefSpy.close).toHaveBeenCalled();
    expect(router.navigate).toHaveBeenCalledWith(['/app/scenario-selection']);
  });

  it('generates and saves a PDF onDownloadSession', async () => {
    await createDialog();

    const mockPdf = jasmine.createSpyObj(
      'jsPDF',
      ['setFont', 'setFontSize', 'text', 'splitTextToSize', 'addPage', 'save'],
      { internal: { pageSize: { getWidth: () => 210, getHeight: () => 297 } } },
    );
    mockPdf.splitTextToSize.and.callFake((t: string) => [t]);
    spyOn(pdfDeps, 'createPdf').and.returnValue(Promise.resolve(mockPdf));

    await component.onDownloadSession();
    expect(mockPdf.save).toHaveBeenCalledWith('session-feedback.pdf');
  });

  it('renders action buttons and app-feedback-display', async () => {
    await createDialog();

    const buttons = Array.from(
      fixture.nativeElement.querySelectorAll('button.action-button') as NodeListOf<Element>,
    ).map((btn) => btn.textContent?.trim() ?? '');

    expect(buttons.some((text) => text.includes('Download Session'))).toBeTrue();
    expect(buttons.some((text) => text.includes('New Session'))).toBeTrue();
    expect(buttons.some((text) => text.includes('Return to Home Page'))).toBeTrue();
    expect(fixture.nativeElement.querySelector('app-feedback-display')).toBeTruthy();
  });
});
