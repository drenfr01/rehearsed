import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { MatSnackBar } from '@angular/material/snack-bar';
import { AgentVoiceResponse, CustomVoiceCreateResponse } from '@core/api';
import { AudioPreviewService } from '@core/services/audio-preview.service';
import { environment } from '../../../environments/environment';
import { AdminVoices } from './admin-voices';

const VOICES_URL = `${environment.baseUrl}/api/v1/admin/voices`;

describe('AdminVoices', () => {
  let fixture: ComponentFixture<AdminVoices>;
  let component: AdminVoices;
  let httpTesting: HttpTestingController;
  let previewSpy: jasmine.SpyObj<AudioPreviewService>;
  let snackBarSpy: jasmine.SpyObj<MatSnackBar>;

  const prebuiltVoice: AgentVoiceResponse = {
    id: 1,
    voice_name: 'Puck',
    display_name: null,
    voice_type: 'prebuilt',
  };

  const customVoice: AgentVoiceResponse = {
    id: 2,
    voice_name: 'voice_ash_01',
    display_name: 'Ash (8th Grader)',
    voice_type: 'prompted',
    prompt: 'Confident 13-year-old boy with a clear American accent.',
    base_voice: 'Puck',
    gender: 'male',
    pitch: 'medium',
    accent: 'American',
    live_fallback_voice_name: 'Puck',
  };

  beforeEach(async () => {
    previewSpy = jasmine.createSpyObj<AudioPreviewService>(
      'AudioPreviewService',
      ['playBase64Audio', 'stop'],
      { playingKey: signal<string | null>(null).asReadonly() },
    );
    snackBarSpy = jasmine.createSpyObj<MatSnackBar>('MatSnackBar', ['open']);

    await TestBed.configureTestingModule({
      imports: [AdminVoices],
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: AudioPreviewService, useValue: previewSpy },
        { provide: MatSnackBar, useValue: snackBarSpy },
      ],
    }).compileComponents();

    httpTesting = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(AdminVoices);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  afterEach(() => {
    httpTesting.verify();
  });

  it('loads prebuilt and custom voices and splits prebuilt options for Live fallback', async () => {
    httpTesting.expectOne(VOICES_URL).flush([prebuiltVoice, customVoice]);
    await fixture.whenStable();
    fixture.detectChanges();

    expect(component.voices().length).toBe(2);
    expect(component.prebuiltVoices().map((v) => v.voice_name)).toEqual(['Puck']);
  });

  it('creates a custom voice persona, appends it, and plays the returned sample audio', async () => {
    httpTesting.expectOne(VOICES_URL).flush([prebuiltVoice]);
    await fixture.whenStable();

    component.openCreateForm();
    component.formModel.set({
      display_name: 'Sage (Youthful)',
      prompt:
        'A young adult female speaker with a warm, bright voice, a clear American accent, and a thoughtful, curious conversational cadence.',
      base_voice: 'Puck',
      live_fallback_voice_name: 'Puck',
    });

    component.createCustomVoice();

    const req = httpTesting.expectOne(VOICES_URL);
    expect(req.request.method).toBe('POST');
    expect(req.request.body).toEqual({
      display_name: 'Sage (Youthful)',
      prompt:
        'A young adult female speaker with a warm, bright voice, a clear American accent, and a thoughtful, curious conversational cadence.',
      base_voice: 'Puck',
      live_fallback_voice_name: 'Puck',
    });

    const created: CustomVoiceCreateResponse = {
      id: 3,
      voice_name: 'voice_sage_02',
      display_name: 'Sage (Youthful)',
      voice_type: 'prompted',
      prompt:
        'A young adult female speaker with a warm, bright voice, a clear American accent, and a thoughtful, curious conversational cadence.',
      base_voice: 'Puck',
      live_fallback_voice_name: 'Puck',
      sample_audio_base64: btoa('RIFFsampleWAVE'),
      sample_audio_mime_type: 'audio/wav',
    };
    req.flush(created);

    expect(component.voices().some((v) => v.voice_name === 'voice_sage_02')).toBeTrue();
    expect(component.showCreateForm()).toBeFalse();
    expect(previewSpy.playBase64Audio).toHaveBeenCalledWith(
      'voice-3',
      created.sample_audio_base64!,
      'audio/wav',
    );
  });

  it('previews a voice using the current sample line and plays returned WAV audio', async () => {
    httpTesting.expectOne(VOICES_URL).flush([prebuiltVoice, customVoice]);
    await fixture.whenStable();

    component.previewVoice(customVoice);

    const req = httpTesting.expectOne(`${VOICES_URL}/2/preview`);
    expect(req.request.method).toBe('POST');
    expect(req.request.body.text).toBe(component.previewText());
    req.flush({ audio_base64: btoa('RIFFpreviewWAVE'), mime_type: 'audio/wav' });

    expect(previewSpy.playBase64Audio).toHaveBeenCalledWith(
      'voice-2',
      btoa('RIFFpreviewWAVE'),
      'audio/wav',
    );
  });

  it('prefills base_voice and live fallback when remixing an existing voice', async () => {
    httpTesting.expectOne(VOICES_URL).flush([prebuiltVoice, customVoice]);
    await fixture.whenStable();

    component.startRemix(prebuiltVoice);
    expect(component.showCreateForm()).toBeTrue();
    expect(component.formModel().base_voice).toBe('Puck');
    expect(component.formModel().live_fallback_voice_name).toBe('Puck');
  });

  it('deletes a custom voice after confirmation and removes it from the list', async () => {
    httpTesting.expectOne(VOICES_URL).flush([prebuiltVoice, customVoice]);
    await fixture.whenStable();

    spyOn(window, 'confirm').and.returnValue(true);
    component.deleteCustomVoice(customVoice);

    const req = httpTesting.expectOne(`${VOICES_URL}/2`);
    expect(req.request.method).toBe('DELETE');
    req.flush({ message: 'Custom voice deleted successfully' });

    expect(component.voices().map((v) => v.id)).toEqual([1]);
  });

  it('inserts the example prompt when pressing Tab on an empty description', async () => {
    httpTesting.expectOne(VOICES_URL).flush([prebuiltVoice]);
    await fixture.whenStable();
    component.openCreateForm();
    fixture.detectChanges();

    const textarea: HTMLTextAreaElement = fixture.nativeElement.querySelector('textarea');
    const tabEmpty = new KeyboardEvent('keydown', { key: 'Tab', cancelable: true });
    textarea.dispatchEvent(tabEmpty);
    fixture.detectChanges();

    expect(tabEmpty.defaultPrevented).toBeTrue();
    expect(component.formModel().prompt).toBe(textarea.placeholder);

    const tabFilled = new KeyboardEvent('keydown', { key: 'Tab', cancelable: true });
    textarea.dispatchEvent(tabFilled);
    expect(tabFilled.defaultPrevented).toBeFalse();
  });

  it('inserts the example prompt when clicking the Use example button', async () => {
    httpTesting.expectOne(VOICES_URL).flush([prebuiltVoice]);
    await fixture.whenStable();
    component.openCreateForm();
    fixture.detectChanges();

    const textarea: HTMLTextAreaElement = fixture.nativeElement.querySelector('textarea');
    const useExampleButton: HTMLButtonElement = fixture.nativeElement.querySelector(
      '[data-testid="use-example-prompt"]',
    );
    expect(useExampleButton).toBeTruthy();

    useExampleButton.click();
    fixture.detectChanges();

    expect(component.formModel().prompt).toBe(textarea.placeholder);
  });
});
