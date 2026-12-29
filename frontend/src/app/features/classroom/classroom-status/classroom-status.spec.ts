import { ComponentFixture, TestBed } from '@angular/core/testing';
import { AgentResponse } from '@core/api';
import { Message } from '@core/models/chat-graph.model';
import { ClassroomStatus } from './classroom-status';

describe('ClassroomStatus', () => {
  let component: ClassroomStatus;
  let fixture: ComponentFixture<ClassroomStatus>;

  const mockAgents: AgentResponse[] = [
    {
      id: 'a1',
      name: 'Alice',
      scenario_id: 1,
      agent_personality_id: 1,
      voice: 'v',
      display_text_color: 'Light Blue',
      avatar_gcs_uri: 'avatars/alice.png',
      objective: '',
      instructions: '',
      constraints: '',
      context: '',
      created_at: '2026-01-01T00:00:00Z',
    },
    {
      id: 'a2',
      name: 'Bob',
      scenario_id: 1,
      agent_personality_id: 1,
      voice: 'v',
      display_text_color: 'pink',
      avatar_gcs_uri: 'gs://bucket/bob.png',
      objective: '',
      instructions: '',
      constraints: '',
      context: '',
      created_at: '2026-01-01T00:00:00Z',
    },
  ];

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ClassroomStatus],
    }).compileComponents();

    fixture = TestBed.createComponent(ClassroomStatus);
    component = fixture.componentInstance;
  });

  it('should render loading, error, and empty states from inputs', () => {
    fixture.componentRef.setInput('isLoading', true);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Loading students...');

    fixture.componentRef.setInput('isLoading', false);
    fixture.componentRef.setInput('error', 'Failed to load students');
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Failed to load students');

    fixture.componentRef.setInput('error', '');
    fixture.componentRef.setInput('agents', []);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('No students in this scenario');
  });

  it('should compute student statuses with message counts, avatar URLs, and color classes', () => {
    const messages: Message[] = [
      { role: 'user', content: 'Hello class' },
      { role: 'assistant', student_name: 'Alice', content: 'Hi!' },
      { role: 'assistant', student_name: 'Alice', content: 'Another thought' },
    ];
    fixture.componentRef.setInput('agents', mockAgents);
    fixture.componentRef.setInput('messages', messages);
    fixture.detectChanges();

    const statuses = component['studentStatuses']();
    expect(statuses.length).toBe(2);
    expect(statuses[0].messageCount).toBe(2);
    expect(statuses[0].avatarUrl).toBe('/avatars/alice.png');
    expect(statuses[0].colorClass).toBe('student-light-blue');
    expect(statuses[1].messageCount).toBe(0);
    expect(statuses[1].avatarUrl).toContain('storage.cloud.google.com/bucket/bob.png');
    expect(statuses[1].colorClass).toBe('student-teal');
  });
});
