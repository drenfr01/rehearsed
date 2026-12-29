import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting, HttpTestingController } from '@angular/common/http/testing';
import { ChatGraphService } from './chat-graph.service';
import { environment } from '../../../environments/environment';
import { ChatRequest, ChatResponse } from '../models/chat-graph.model';

describe('ChatGraphService', () => {
  let service: ChatGraphService;
  let httpTesting: HttpTestingController;

  beforeEach(() => {
    localStorage.clear();
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    service = TestBed.inject(ChatGraphService);
    httpTesting = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    httpTesting.verify();
    localStorage.clear();
  });

  it('should be created', () => {
    expect(service).toBeTruthy();
  });

  it('should start with empty graph messages', () => {
    expect(service.loadedGraphMessages()).toEqual([]);
  });

  it('should start with empty inline feedback', () => {
    expect(service.loadedInlineFeedback()).toEqual([]);
  });

  it('should start with empty summary feedback', () => {
    expect(service.loadedSummaryFeedback()).toBe('');
  });

  it('should start with null feedback status', () => {
    expect(service.loadedFeedbackStatus()).toBeNull();
  });

  describe('resetGraphMessages', () => {
    it('should clear messages and inline feedback', () => {
      service.resetGraphMessages();
      expect(service.loadedGraphMessages()).toEqual([]);
      expect(service.loadedInlineFeedback()).toEqual([]);
    });

    it('should remove localStorage entries', () => {
      localStorage.setItem(
        'chat_graph_messages',
        JSON.stringify([{ role: 'user', content: 'hi' }]),
      );
      localStorage.setItem('chat_inline_feedback', JSON.stringify(['good']));
      service.resetGraphMessages();
      expect(localStorage.getItem('chat_graph_messages')).toBeNull();
      expect(localStorage.getItem('chat_inline_feedback')).toBeNull();
    });
  });

  describe('getTtsStatus', () => {
    it('should return undefined for unknown audio id', () => {
      expect(service.getTtsStatus('unknown')).toBeUndefined();
    });

    it('should return undefined when audioId is undefined', () => {
      expect(service.getTtsStatus(undefined)).toBeUndefined();
    });
  });

  describe('sendGraphRequest', () => {
    const mockResponse: ChatResponse = {
      messages: [],
      interrupt_task: '',
      interrupt_value: '',
      interrupt_value_type: 'text',
      student_responses: [],
      inline_feedback: ['Good job'],
      feedback_request_id: '',
      summary_feedback: '',
      summary: '',
      answering_student: 0,
      appropriate_response: true,
      appropriate_explanation: '',
      learning_goals_achieved: false,
      transcribed_text: '',
      interrupt: [],
    };

    it('should send a POST request to the chat endpoint', () => {
      const chatRequest: ChatRequest = {
        messages: [{ role: 'user', content: 'Hello' }],
        is_resumption: false,
        resumption_text: '',
        resumption_approved: false,
      };

      service.sendGraphRequest(chatRequest, true).subscribe();

      const req = httpTesting.expectOne(`${environment.baseUrl}/api/v1/chatbot/chat`);
      expect(req.request.method).toBe('POST');
      expect(req.request.body).toEqual(chatRequest);
      req.flush(mockResponse);
    });

    it('should add user messages for initial request', () => {
      const chatRequest: ChatRequest = {
        messages: [{ role: 'user', content: 'Hello' }],
        is_resumption: false,
        resumption_text: '',
        resumption_approved: false,
      };

      service.sendGraphRequest(chatRequest, true).subscribe();

      const messages = service.loadedGraphMessages();
      expect(messages.length).toBe(1);
      expect(messages[0].content).toBe('Hello');

      httpTesting.expectOne(`${environment.baseUrl}/api/v1/chatbot/chat`).flush(mockResponse);
    });

    it('should add resumption message for non-initial request', () => {
      const chatRequest: ChatRequest = {
        messages: [],
        is_resumption: true,
        resumption_text: 'Continue',
        resumption_approved: true,
      };

      service.sendGraphRequest(chatRequest, false).subscribe();

      const messages = service.loadedGraphMessages();
      expect(messages.length).toBe(1);
      expect(messages[0].role).toBe('user');
      expect(messages[0].content).toBe('Continue');

      httpTesting.expectOne(`${environment.baseUrl}/api/v1/chatbot/chat`).flush(mockResponse);
    });

    it('should set inline feedback from response', () => {
      const chatRequest: ChatRequest = {
        messages: [{ role: 'user', content: 'Hello' }],
        is_resumption: false,
        resumption_text: '',
        resumption_approved: false,
      };

      service.sendGraphRequest(chatRequest, true).subscribe();

      const req = httpTesting.expectOne(`${environment.baseUrl}/api/v1/chatbot/chat`);
      req.flush(mockResponse);

      expect(service.loadedInlineFeedback()).toEqual(['Good job']);
      expect(service.loadedFeedbackStatus()).toBe('ready');
    });

    it('should handle interrupt with student responses', () => {
      const responseWithInterrupt: ChatResponse = {
        ...mockResponse,
        interrupt_task: 'student_response',
        interrupt_value: 'Student answer',
        interrupt_value_type: 'text',
        student_responses: [
          {
            student_response: 'Answer',
            student_details: {
              id: 'a1',
              name: 'Alice',
              objective: '',
              instructions: '',
              constraints: '',
            },
            student_personality: { id: '1', name: 'Curious', personality_description: '' },
            audio_base64: '',
          },
        ],
      };

      const chatRequest: ChatRequest = {
        messages: [{ role: 'user', content: 'Hello' }],
        is_resumption: false,
        resumption_text: '',
        resumption_approved: false,
      };

      service.sendGraphRequest(chatRequest, true).subscribe();
      httpTesting
        .expectOne(`${environment.baseUrl}/api/v1/chatbot/chat`)
        .flush(responseWithInterrupt);

      const messages = service.loadedGraphMessages();
      const assistantMsg = messages.find((m) => m.role === 'assistant');
      expect(assistantMsg).toBeTruthy();
      expect(assistantMsg!.content).toBe('Student answer');
      expect(assistantMsg!.student_name).toBe('Alice');
    });
  });

  describe('localStorage persistence', () => {
    it('should load graph messages from localStorage on construction', () => {
      const storedMessages = [{ role: 'user' as const, content: 'stored' }];
      localStorage.setItem('chat_graph_messages', JSON.stringify(storedMessages));

      TestBed.resetTestingModule();
      TestBed.configureTestingModule({
        providers: [provideHttpClient(), provideHttpClientTesting()],
      });
      const freshService = TestBed.inject(ChatGraphService);

      expect(freshService.loadedGraphMessages()).toEqual(storedMessages);
    });

    it('should handle corrupted localStorage gracefully', () => {
      localStorage.setItem('chat_graph_messages', 'not-json');

      TestBed.resetTestingModule();
      TestBed.configureTestingModule({
        providers: [provideHttpClient(), provideHttpClientTesting()],
      });
      const freshService = TestBed.inject(ChatGraphService);

      expect(freshService.loadedGraphMessages()).toEqual([]);
    });

    it('should strip audio_base64 before persisting messages to localStorage', () => {
      const responseWithAudio: ChatResponse = {
        messages: [],
        interrupt_task: 'student_response',
        interrupt_value: 'Hello!',
        interrupt_value_type: 'text',
        student_responses: [
          {
            student_response: 'Hello!',
            student_details: {
              id: 'a1',
              name: 'Alice',
              objective: '',
              instructions: '',
              constraints: '',
            },
            student_personality: { id: '1', name: 'Curious', personality_description: '' },
            audio_id: 'aud-1',
            audio_base64: 'QUJDREVGRw==',
          },
        ],
        inline_feedback: ['Good'],
        feedback_request_id: '',
        summary_feedback: '',
        summary: '',
        answering_student: 0,
        appropriate_response: true,
        appropriate_explanation: '',
        learning_goals_achieved: false,
        transcribed_text: '',
        interrupt: [],
      };

      service
        .sendGraphRequest(
          {
            messages: [{ role: 'user', content: 'Hi' }],
            is_resumption: false,
            resumption_text: '',
            resumption_approved: false,
          },
          true,
        )
        .subscribe();

      httpTesting.expectOne(`${environment.baseUrl}/api/v1/chatbot/chat`).flush(responseWithAudio);
      TestBed.flushEffects();

      const persisted = JSON.parse(localStorage.getItem('chat_graph_messages') || '[]') as Array<
        Record<string, unknown>
      >;
      const assistant = persisted.find((m) => m['role'] === 'assistant');
      expect(assistant).toBeTruthy();
      expect(assistant!['audio_base64']).toBeUndefined();
      expect(assistant!['audio_id']).toBe('aud-1');

      const inMemoryAssistant = service.loadedGraphMessages().find((m) => m.role === 'assistant');
      expect(inMemoryAssistant?.audio_base64).toBeUndefined();
      expect(service.getTtsStatus('aud-1')).toBe('ready');
      expect(service.loadedStudentResponses()[0].audio_base64).toBe('');
    });

    it('should swallow localStorage QuotaExceededError without crashing', () => {
      spyOn(localStorage, 'setItem').and.throwError(
        new DOMException('Quota exceeded', 'QuotaExceededError'),
      );
      spyOn(console, 'warn');

      service
        .sendGraphRequest(
          {
            messages: [{ role: 'user', content: 'Hi' }],
            is_resumption: false,
            resumption_text: '',
            resumption_approved: false,
          },
          true,
        )
        .subscribe();
      httpTesting.expectOne(`${environment.baseUrl}/api/v1/chatbot/chat`).flush({
        messages: [],
        interrupt_task: '',
        interrupt_value: '',
        interrupt_value_type: 'text',
        student_responses: [],
        inline_feedback: ['ok'],
        feedback_request_id: '',
        summary_feedback: '',
        summary: '',
        answering_student: 0,
        appropriate_response: true,
        appropriate_explanation: '',
        learning_goals_achieved: false,
        transcribed_text: '',
        interrupt: [],
      });

      expect(() => TestBed.flushEffects()).not.toThrow();
      expect(console.warn).toHaveBeenCalled();
    });

    it('should use LRU eviction without re-serializing localStorage on cache refetch', () => {
      jasmine.clock().install();
      try {
        const makeResp = (idx: number): ChatResponse => ({
          messages: [],
          interrupt_task: 'student_response',
          interrupt_value: `Msg ${idx}`,
          interrupt_value_type: 'text',
          student_responses: [
            {
              student_response: `Msg ${idx}`,
              student_details: {
                id: 'a1',
                name: 'Alice',
                objective: '',
                instructions: '',
                constraints: '',
              },
              student_personality: { id: '1', name: 'Curious', personality_description: '' },
              audio_id: `aud-${idx}`,
              audio_base64: `b64-${idx}`,
            },
          ],
          inline_feedback: ['ok'],
          feedback_request_id: '',
          summary_feedback: '',
          summary: '',
          answering_student: 0,
          appropriate_response: true,
          appropriate_explanation: '',
          learning_goals_achieved: false,
          transcribed_text: '',
          interrupt: [],
        });

        const sendOne = (idx: number) => {
          service
            .sendGraphRequest(
              {
                messages: [{ role: 'user', content: `Q${idx}` }],
                is_resumption: false,
                resumption_text: '',
                resumption_approved: false,
              },
              true,
            )
            .subscribe();
          httpTesting.expectOne(`${environment.baseUrl}/api/v1/chatbot/chat`).flush(makeResp(idx));
        };

        for (let i = 0; i < 20; i++) {
          sendOne(i);
        }

        // Access aud-0 to promote it as most recently used; aud-1 becomes the LRU entry
        let promotedAudio = '';
        service.ensureTtsAudio('aud-0').subscribe((val) => (promotedAudio = val));
        expect(promotedAudio).toBe('b64-0');

        sendOne(20);
        TestBed.flushEffects();

        // aud-0 should still be cached (no HTTP call)
        let stillCached = '';
        service.ensureTtsAudio('aud-0').subscribe((val) => (stillCached = val));
        expect(stillCached).toBe('b64-0');

        // aud-1 should have been evicted and refetched without touching localStorage again
        const setItemSpy = spyOn(localStorage, 'setItem');
        let refetchedAudio = '';
        service.ensureTtsAudio('aud-1').subscribe((val) => (refetchedAudio = val));
        jasmine.clock().tick(0);
        const refetch = httpTesting.expectOne(`${environment.baseUrl}/api/v1/tts/aud-1`);
        refetch.flush({ status: 'ready', audio_base64: 'refetched-1' });
        TestBed.flushEffects();

        expect(refetchedAudio).toBe('refetched-1');
        expect(setItemSpy).not.toHaveBeenCalled();
      } finally {
        jasmine.clock().uninstall();
      }
    });

    it('should cancel in-flight TTS and feedback polls on resetGraphMessages without marking failed', () => {
      jasmine.clock().install();
      try {
        service.ensureTtsAudio('aud-inflight').subscribe();
        service.ensureInlineFeedback('fb-inflight').subscribe();
        jasmine.clock().tick(0);

        httpTesting.expectOne(`${environment.baseUrl}/api/v1/tts/aud-inflight`);
        httpTesting.expectOne(`${environment.baseUrl}/api/v1/chatbot/feedback/fb-inflight`);

        service.resetGraphMessages();
        jasmine.clock().tick(5000);

        httpTesting.expectNone(`${environment.baseUrl}/api/v1/tts/aud-inflight`);
        httpTesting.expectNone(`${environment.baseUrl}/api/v1/chatbot/feedback/fb-inflight`);
        expect(service.getTtsStatus('aud-inflight')).toBeUndefined();
        expect(service.loadedFeedbackStatus()).not.toBe('failed');
      } finally {
        jasmine.clock().uninstall();
      }
    });
  });
});
