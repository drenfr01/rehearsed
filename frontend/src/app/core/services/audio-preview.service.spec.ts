import { TestBed } from '@angular/core/testing';
import { AUDIO_ELEMENT_FACTORY, AudioPreviewService } from './audio-preview.service';

class FakeAudioElement {
  src = '';
  onended: (() => void) | null = null;
  onerror: (() => void) | null = null;
  played = false;
  paused = false;

  play(): Promise<void> {
    this.played = true;
    return Promise.resolve();
  }

  pause(): void {
    this.paused = true;
  }
}

describe('AudioPreviewService', () => {
  let service: AudioPreviewService;
  let createdElements: FakeAudioElement[];
  let createObjectUrlSpy: jasmine.Spy;
  let revokeObjectUrlSpy: jasmine.Spy;

  beforeEach(() => {
    createdElements = [];
    createObjectUrlSpy = spyOn(URL, 'createObjectURL').and.callFake(
      () => `blob:test-${createdElements.length}`,
    );
    revokeObjectUrlSpy = spyOn(URL, 'revokeObjectURL');

    TestBed.configureTestingModule({
      providers: [
        {
          provide: AUDIO_ELEMENT_FACTORY,
          useValue: () => {
            const el = new FakeAudioElement();
            createdElements.push(el);
            return el as unknown as HTMLAudioElement;
          },
        },
      ],
    });
    service = TestBed.inject(AudioPreviewService);
  });

  it('plays base64 audio, tracks playingKey, and revokes the Blob URL on completion', () => {
    const base64 = btoa('RIFFtestWAVE');
    service.playBase64Audio('voice-1', base64, 'audio/wav');

    expect(service.playingKey()).toBe('voice-1');
    expect(createdElements.length).toBe(1);
    expect(createdElements[0].played).toBeTrue();
    expect(createObjectUrlSpy).toHaveBeenCalledTimes(1);

    createdElements[0].onended?.();
    expect(service.playingKey()).toBeNull();
    expect(revokeObjectUrlSpy).toHaveBeenCalledTimes(1);
  });

  it('stops previous playback and revokes previous Blob URL when starting a new preview', () => {
    const base64 = btoa('RIFFtestWAVE');
    service.playBase64Audio('voice-1', base64, 'audio/wav');
    service.playBase64Audio('voice-2', base64, 'audio/wav');

    expect(createdElements[0].paused).toBeTrue();
    expect(revokeObjectUrlSpy).toHaveBeenCalledTimes(1);
    expect(service.playingKey()).toBe('voice-2');

    service.stop();
    expect(createdElements[1].paused).toBeTrue();
    expect(service.playingKey()).toBeNull();
    expect(revokeObjectUrlSpy).toHaveBeenCalledTimes(2);
  });
});
