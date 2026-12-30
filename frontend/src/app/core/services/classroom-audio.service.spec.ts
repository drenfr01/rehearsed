import { TestBed } from '@angular/core/testing';
import { ClassroomAudioService } from './classroom-audio.service';

describe('ClassroomAudioService', () => {
  let service: ClassroomAudioService;

  beforeEach(() => {
    TestBed.configureTestingModule({});
    service = TestBed.inject(ClassroomAudioService);
  });

  it('caches audio keyed by turn ID and evicts oldest entries past 20', () => {
    for (let i = 0; i < 22; i++) {
      service.cacheAudio(`t-${i}`, btoa(`audio-${i}`));
    }
    expect(service.hasAudio('t-0')).toBeFalse();
    expect(service.hasAudio('t-1')).toBeFalse();
    expect(service.hasAudio('t-2')).toBeTrue();
    expect(service.hasAudio('t-21')).toBeTrue();
  });

  it('clears cache and playback state cleanly', () => {
    service.cacheAudio('t1', btoa('hello'));
    expect(service.hasAudio('t1')).toBeTrue();
    service.clearCache();
    expect(service.hasAudio('t1')).toBeFalse();
    expect(service.playingKey()).toBeNull();
    expect(service.isPlaying()).toBeFalse();
  });

  it('caches recorded audio blobs keyed by message audio key and clears them on clearCache', () => {
    const blob = new Blob([new Uint8Array([1, 2, 3])], { type: 'audio/webm' });
    service.cacheBlob('user-t1', blob);
    expect(service.hasAudio('user-t1')).toBeTrue();

    service.clearCache();
    expect(service.hasAudio('user-t1')).toBeFalse();
  });
});
