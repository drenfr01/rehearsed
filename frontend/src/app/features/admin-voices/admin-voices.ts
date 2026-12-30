import { Component, computed, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { form, FormField, minLength, required } from '@angular/forms/signals';
import { RouterModule } from '@angular/router';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { MatTableModule } from '@angular/material/table';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AgentVoiceResponse, CustomVoiceCreateRequest, CustomVoiceCreateResponse } from '@core/api';
import { AdminService } from '@core/services/admin.service';
import { AudioPreviewService } from '@core/services/audio-preview.service';
import { formatVoiceLabel } from '@core/utils/format.util';
import { extractHttpErrorMessage } from '@core/utils/http-error.util';
import {
  connectResourceErrorToasts,
  safeResourceValue,
  updateResourceValue,
} from '@core/utils/resource.util';
import { LoadingSpinner } from '@shared/loading-spinner/loading-spinner';

interface CustomVoiceFormModel {
  display_name: string;
  prompt: string;
  base_voice: string;
  live_fallback_voice_name: string;
}

const DEFAULT_PREVIEW_LINE =
  "Wait, if the slope is two-fifths, doesn't the line still cross the y-axis at one?";

const DEFAULT_PROMPT_PLACEHOLDER =
  'A young adult male speaker with a light, bright tenor voice, a crisp British London accent, and a hesitant, thoughtful, curious conversational cadence.';

const EMPTY_FORM_MODEL: CustomVoiceFormModel = {
  display_name: '',
  prompt: '',
  base_voice: '',
  live_fallback_voice_name: '',
};

@Component({
  selector: 'app-admin-voices',
  imports: [
    RouterModule,
    FormField,
    MatTableModule,
    MatButtonModule,
    MatIconModule,
    MatCardModule,
    MatFormFieldModule,
    MatInputModule,
    MatProgressBarModule,
    MatSelectModule,
    MatSnackBarModule,
    MatTooltipModule,
    LoadingSpinner,
  ],
  templateUrl: './admin-voices.html',
  styleUrl: './admin-voices.css',
})
export class AdminVoices {
  private readonly adminService = inject(AdminService);
  private readonly audioPreview = inject(AudioPreviewService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly snackBar = inject(MatSnackBar);

  private readonly voicesResource = this.adminService.createVoicesResource();

  readonly voices = computed(() => safeResourceValue(this.voicesResource, []));
  readonly prebuiltVoices = computed(() =>
    this.voices().filter((voice) => voice.voice_type !== 'prompted'),
  );
  readonly isLoading = this.voicesResource.isLoading;
  readonly showCreateForm = signal(false);
  readonly isCreating = signal(false);
  readonly previewingVoiceId = signal<number | null>(null);
  readonly deletingVoiceId = signal<number | null>(null);
  readonly previewText = signal(DEFAULT_PREVIEW_LINE);
  readonly playingKey = this.audioPreview.playingKey;

  protected readonly promptPlaceholder = DEFAULT_PROMPT_PLACEHOLDER;
  protected readonly displayedColumns: string[] = [
    'label',
    'voice_type',
    'details',
    'live_fallback',
    'actions',
  ];

  readonly formModel = signal<CustomVoiceFormModel>({ ...EMPTY_FORM_MODEL });
  protected readonly isPromptEmpty = computed(() => this.formModel().prompt.trim().length === 0);

  protected readonly voiceForm = form(this.formModel, (s) => {
    required(s.display_name, { message: 'Display name is required' });
    minLength(s.display_name, 2, { message: 'Display name must be at least 2 characters' });
    required(s.prompt, { message: 'Voice description prompt is required' });
    minLength(s.prompt, 10, { message: 'Describe the voice in at least 10 characters' });
  });

  constructor() {
    connectResourceErrorToasts([
      { resource: this.voicesResource, message: 'Failed to load agent voices' },
    ]);
    this.destroyRef.onDestroy(() => this.audioPreview.stop());
  }

  openCreateForm(): void {
    this.showCreateForm.set(true);
  }

  toggleCreateForm(): void {
    if (this.showCreateForm()) {
      this.closeCreateForm();
      return;
    }
    this.openCreateForm();
  }

  closeCreateForm(): void {
    this.showCreateForm.set(false);
    this.formModel.set({ ...EMPTY_FORM_MODEL });
  }

  startRemix(voice: AgentVoiceResponse): void {
    const fallback =
      voice.voice_type === 'prompted' ? (voice.live_fallback_voice_name ?? '') : voice.voice_name;
    this.formModel.set({
      ...EMPTY_FORM_MODEL,
      base_voice: voice.voice_name,
      live_fallback_voice_name: fallback,
    });
    this.showCreateForm.set(true);
  }

  updatePreviewText(value: string): void {
    this.previewText.set(value);
  }

  usePromptExample(target?: HTMLTextAreaElement): void {
    this.formModel.update((model) => ({ ...model, prompt: this.promptPlaceholder }));
    target?.focus();
  }

  onPromptKeydown(event: KeyboardEvent): void {
    if (event.key !== 'Tab' || event.shiftKey || !this.isPromptEmpty()) {
      return;
    }
    event.preventDefault();
    this.usePromptExample();
  }

  createCustomVoice(): void {
    if (this.voiceForm().invalid() || this.isCreating()) return;
    const payload = this.buildCreatePayload();
    this.isCreating.set(true);

    this.adminService
      .createCustomVoice(payload)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (created) => this.handleVoiceCreated(created),
        error: (err: unknown) => {
          this.isCreating.set(false);
          this.snackBar.open(
            extractHttpErrorMessage(err, 'Failed to design custom voice'),
            'Close',
            { duration: 5000 },
          );
        },
      });
  }

  previewVoice(voice: AgentVoiceResponse): void {
    const key = `voice-${voice.id}`;
    if (this.playingKey() === key) {
      this.audioPreview.stop();
      return;
    }
    const text = this.previewText().trim() || DEFAULT_PREVIEW_LINE;
    this.previewingVoiceId.set(voice.id);

    this.adminService
      .previewVoice(voice.id, { text })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (result) => {
          this.previewingVoiceId.set(null);
          this.audioPreview.playBase64Audio(key, result.audio_base64, result.mime_type);
        },
        error: (err: unknown) => {
          this.previewingVoiceId.set(null);
          this.snackBar.open(extractHttpErrorMessage(err, 'Failed to preview voice'), 'Close', {
            duration: 5000,
          });
        },
      });
  }

  deleteCustomVoice(voice: AgentVoiceResponse): void {
    const label = formatVoiceLabel(voice);
    if (!confirm(`Delete custom voice "${label}"? This also removes it from Vertex AI.`)) return;

    this.deletingVoiceId.set(voice.id);
    this.adminService
      .deleteCustomVoice(voice.id)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => {
          this.deletingVoiceId.set(null);
          if (this.playingKey() === `voice-${voice.id}`) {
            this.audioPreview.stop();
          }
          updateResourceValue(this.voicesResource, (list) =>
            list.filter((item) => item.id !== voice.id),
          );
          this.snackBar.open(`Deleted custom voice "${label}"`, 'Close', { duration: 3000 });
        },
        error: (err: unknown) => {
          this.deletingVoiceId.set(null);
          this.snackBar.open(
            extractHttpErrorMessage(err, 'Failed to delete custom voice'),
            'Close',
            { duration: 5000 },
          );
        },
      });
  }

  private buildCreatePayload(): CustomVoiceCreateRequest {
    const value = this.formModel();
    return {
      display_name: value.display_name.trim(),
      prompt: value.prompt.trim(),
      base_voice: value.base_voice.trim() || null,
      live_fallback_voice_name: value.live_fallback_voice_name.trim() || null,
    };
  }

  private handleVoiceCreated(created: CustomVoiceCreateResponse): void {
    this.isCreating.set(false);
    const {
      sample_audio_base64: sampleAudio,
      sample_audio_mime_type: sampleMime,
      ...voiceRecord
    } = created;

    updateResourceValue(this.voicesResource, (list) => [...list, voiceRecord]);
    this.closeCreateForm();
    this.snackBar.open(
      `Custom voice "${voiceRecord.display_name || voiceRecord.voice_name}" created`,
      'Close',
      { duration: 3500 },
    );

    if (sampleAudio) {
      this.audioPreview.playBase64Audio(
        `voice-${voiceRecord.id}`,
        sampleAudio,
        sampleMime || 'audio/wav',
      );
    }
  }
}
