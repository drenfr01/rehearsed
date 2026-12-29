import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { AgentResponse, ScenarioWithOwnerResponse } from '@core/api';
import { environment } from '../../../../environments/environment';
import { ClassroomStatus } from './classroom-status';

describe('ClassroomStatus', () => {
  let component: ClassroomStatus;
  let fixture: ComponentFixture<ClassroomStatus>;
  let httpTesting: HttpTestingController;

  const mockScenario: ScenarioWithOwnerResponse = {
    id: 1,
    name: 'Test',
    description: 'd',
    overview: 'o',
    system_instructions: 'si',
    initial_prompt: 'ip',
    teaching_objectives: 'to',
  };

  beforeEach(async () => {
    localStorage.clear();
    localStorage.setItem('rehearsed_current_scenario', JSON.stringify(mockScenario));

    await TestBed.configureTestingModule({
      imports: [ClassroomStatus],
      providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([])],
    }).compileComponents();

    httpTesting = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(ClassroomStatus);
    component = fixture.componentInstance;
  });

  afterEach(() => {
    httpTesting.verify();
    localStorage.clear();
  });

  async function flushInit(mockAgents: AgentResponse[] = []) {
    fixture.detectChanges();
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/scenario/1/agents`).flush(mockAgents);
    await fixture.whenStable();
    fixture.detectChanges();
  }

  it('should create', async () => {
    await flushInit();
    expect(component).toBeTruthy();
  });

  it('should load agents on init when scenario is set', async () => {
    const mockAgents: AgentResponse[] = [
      {
        id: 'a1',
        name: 'Alice',
        scenario_id: 1,
        agent_personality_id: 1,
        voice: 'v',
        display_text_color: 'teal',
        objective: '',
        instructions: '',
        constraints: '',
        context: '',
        created_at: '2026-01-01T00:00:00Z',
      },
    ];
    await flushInit(mockAgents);
    expect(component['agents']()).toEqual(mockAgents);
  });

  describe('getAvatarUrl', () => {
    it('should return empty string when no avatar_gcs_uri', async () => {
      await flushInit();
      const agent = { id: 'a1', name: 'A' } as AgentResponse;
      expect(component.getAvatarUrl(agent)).toBe('');
    });

    it('should convert GCS URI to HTTP URL', async () => {
      await flushInit();
      const agent = { avatar_gcs_uri: 'gs://bucket/avatar.png' } as AgentResponse;
      expect(component.getAvatarUrl(agent)).toContain('storage.cloud.google.com');
    });

    it('should prepend / for non-GCS avatar paths', async () => {
      await flushInit();
      const agent = { avatar_gcs_uri: 'avatars/alice.png' } as AgentResponse;
      expect(component.getAvatarUrl(agent)).toBe('/avatars/alice.png');
    });
  });

  describe('getColorClass', () => {
    it('should return default for undefined color', async () => {
      await flushInit();
      expect(component.getColorClass(undefined)).toBe('student-teal');
    });

    it('should map known colors', async () => {
      await flushInit();
      expect(component.getColorClass('teal')).toBe('student-teal');
      expect(component.getColorClass('light purple')).toBe('student-light-purple');
      expect(component.getColorClass('coral')).toBe('student-coral');
    });

    it('should return default for unknown colors', async () => {
      await flushInit();
      expect(component.getColorClass('pink')).toBe('student-teal');
    });

    it('should be case-insensitive', async () => {
      await flushInit();
      expect(component.getColorClass('TEAL')).toBe('student-teal');
      expect(component.getColorClass('Light Blue')).toBe('student-light-blue');
    });
  });
});
