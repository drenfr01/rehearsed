import { ApplicationRef } from '@angular/core';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { environment } from '../../../environments/environment';
import { AdminService } from './admin.service';

describe('AdminService', () => {
  let service: AdminService;
  let httpTesting: HttpTestingController;
  const baseUrl = `${environment.baseUrl}/api/v1/admin`;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    service = TestBed.inject(AdminService);
    httpTesting = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    httpTesting.verify();
  });

  it('should be created', () => {
    expect(service).toBeTruthy();
  });

  // ========== User Methods ==========

  describe('User methods', () => {
    it('createUsersResource should GET /users', async () => {
      const resource = TestBed.runInInjectionContext(() => service.createUsersResource());
      TestBed.tick();
      const req = httpTesting.expectOne(`${baseUrl}/users`);
      expect(req.request.method).toBe('GET');
      req.flush([{ id: 1, email: 'a@b.com', is_admin: false, is_approved: true, created_at: '' }]);
      await TestBed.inject(ApplicationRef).whenStable();
      expect(resource.value().length).toBe(1);
    });

    it('createUser should POST /users', () => {
      const userData = { email: 'new@t.com', password: 'pass' };
      service.createUser(userData).subscribe();
      const req = httpTesting.expectOne(`${baseUrl}/users`);
      expect(req.request.method).toBe('POST');
      expect(req.request.body).toEqual(userData);
      req.flush({ id: 1, email: 'new@t.com', is_admin: false, is_approved: false, created_at: '' });
    });

    it('updateUser should PUT /users/:id with query params', () => {
      service.updateUser(3, 'new@t.com', true).subscribe();
      const req = httpTesting.expectOne((r) => r.url === `${baseUrl}/users/3`);
      expect(req.request.method).toBe('PUT');
      expect(req.request.params.get('email')).toBe('new@t.com');
      expect(req.request.params.get('is_admin')).toBe('true');
      req.flush({ id: 3, email: 'new@t.com', is_admin: true, is_approved: true, created_at: '' });
    });

    it('updateUser should omit undefined params', () => {
      service.updateUser(3).subscribe();
      const req = httpTesting.expectOne((r) => r.url === `${baseUrl}/users/3`);
      expect(req.request.params.keys().length).toBe(0);
      req.flush({ id: 3, email: 'e@t.com', is_admin: false, is_approved: true, created_at: '' });
    });

    it('deleteUser should DELETE /users/:id', () => {
      service.deleteUser(2).subscribe((res) => {
        expect(res.message).toBe('deleted');
      });
      const req = httpTesting.expectOne(`${baseUrl}/users/2`);
      expect(req.request.method).toBe('DELETE');
      req.flush({ message: 'deleted' });
    });

    it('createPendingUsersResource should GET /users/pending', async () => {
      const resource = TestBed.runInInjectionContext(() => service.createPendingUsersResource());
      TestBed.tick();
      const req = httpTesting.expectOne(`${baseUrl}/users/pending`);
      expect(req.request.method).toBe('GET');
      req.flush([]);
      await TestBed.inject(ApplicationRef).whenStable();
      expect(resource.value()).toEqual([]);
    });

    it('approveUser should POST /users/:id/approve', () => {
      service.approveUser(7).subscribe();
      const req = httpTesting.expectOne(`${baseUrl}/users/7/approve`);
      expect(req.request.method).toBe('POST');
      req.flush({ id: 7, email: 'u@t.com', is_admin: false, is_approved: true, created_at: '' });
    });

    it('rejectUser should POST /users/:id/reject', () => {
      service.rejectUser(7).subscribe((res) => {
        expect(res.message).toBeDefined();
      });
      const req = httpTesting.expectOne(`${baseUrl}/users/7/reject`);
      expect(req.request.method).toBe('POST');
      req.flush({ message: 'rejected' });
    });
  });

  // ========== AgentPersonality Methods ==========

  describe('AgentPersonality methods', () => {
    it('createAgentPersonalitiesResource should GET /agent-personalities', async () => {
      const resource = TestBed.runInInjectionContext(() =>
        service.createAgentPersonalitiesResource(),
      );
      TestBed.tick();
      const req = httpTesting.expectOne(`${baseUrl}/agent-personalities`);
      expect(req.request.method).toBe('GET');
      req.flush([]);
      await TestBed.inject(ApplicationRef).whenStable();
      expect(resource.value().length).toBe(0);
    });

    it('createAgentPersonality should POST /agent-personalities', () => {
      const data = { name: 'Bold', personality_description: 'description' };
      service.createAgentPersonality(data).subscribe();
      const req = httpTesting.expectOne(`${baseUrl}/agent-personalities`);
      expect(req.request.method).toBe('POST');
      expect(req.request.body).toEqual(data);
      req.flush({ id: 2, ...data, created_at: '' });
    });

    it('updateAgentPersonality should PUT /agent-personalities/:id', () => {
      service.updateAgentPersonality(1, { name: 'Updated' }).subscribe();
      const req = httpTesting.expectOne(`${baseUrl}/agent-personalities/1`);
      expect(req.request.method).toBe('PUT');
      req.flush({ id: 1, name: 'Updated', personality_description: 'desc', created_at: '' });
    });

    it('deleteAgentPersonality should DELETE /agent-personalities/:id', () => {
      service.deleteAgentPersonality(1).subscribe();
      const req = httpTesting.expectOne(`${baseUrl}/agent-personalities/1`);
      expect(req.request.method).toBe('DELETE');
      req.flush({ message: 'deleted' });
    });
  });

  // ========== AgentVoice & Avatar Methods ==========

  describe('AgentVoice and Avatar methods', () => {
    it('createAgentVoicesResource should GET /user-content/agent-voices', async () => {
      const resource = TestBed.runInInjectionContext(() => service.createAgentVoicesResource());
      TestBed.tick();
      const req = httpTesting.expectOne(`${environment.baseUrl}/api/v1/user-content/agent-voices`);
      expect(req.request.method).toBe('GET');
      req.flush([]);
      await TestBed.inject(ApplicationRef).whenStable();
      expect(resource.value()).toEqual([]);
    });

    it('createAvatarsResource should GET /avatars', async () => {
      const resource = TestBed.runInInjectionContext(() => service.createAvatarsResource());
      TestBed.tick();
      const req = httpTesting.expectOne(`${environment.baseUrl}/api/v1/avatars`);
      expect(req.request.method).toBe('GET');
      req.flush([
        { id: 1, name: 'Ash', file_path: 'Ash.jpg' },
        { id: 2, name: 'Sage', file_path: 'Sage.jpg' },
      ]);
      await TestBed.inject(ApplicationRef).whenStable();
      expect(resource.value().length).toBe(2);
    });
  });

  // ========== Agent Methods ==========

  describe('Agent methods', () => {
    it('createAgentsResource should GET /agents', async () => {
      const resource = TestBed.runInInjectionContext(() => service.createAgentsResource());
      TestBed.tick();
      const req = httpTesting.expectOne(`${baseUrl}/agents`);
      expect(req.request.method).toBe('GET');
      req.flush([]);
      await TestBed.inject(ApplicationRef).whenStable();
      expect(resource.value()).toEqual([]);
    });

    it('createAgent should POST /agents', () => {
      const data = { id: 'a1', name: 'Agent', scenario_id: 1, agent_personality_id: 1 };
      service.createAgent(data).subscribe();
      const req = httpTesting.expectOne(`${baseUrl}/agents`);
      expect(req.request.method).toBe('POST');
      req.flush({ ...data });
    });

    it('updateAgent should PUT /agents/:id', () => {
      service.updateAgent('a1', { name: 'Updated' }).subscribe();
      const req = httpTesting.expectOne(`${baseUrl}/agents/a1`);
      expect(req.request.method).toBe('PUT');
      req.flush({ id: 'a1', name: 'Updated' });
    });

    it('deleteAgent should DELETE /agents/:id', () => {
      service.deleteAgent('a1').subscribe();
      const req = httpTesting.expectOne(`${baseUrl}/agents/a1`);
      expect(req.request.method).toBe('DELETE');
      req.flush({ message: 'deleted' });
    });
  });

  // ========== Scenario Methods ==========

  describe('Scenario methods', () => {
    it('createScenariosResource should GET /scenarios', async () => {
      const resource = TestBed.runInInjectionContext(() => service.createScenariosResource());
      TestBed.tick();
      const req = httpTesting.expectOne(`${baseUrl}/scenarios`);
      expect(req.request.method).toBe('GET');
      req.flush([]);
      await TestBed.inject(ApplicationRef).whenStable();
      expect(resource.value()).toEqual([]);
    });

    it('createScenario should POST /scenarios', () => {
      const data = {
        name: 'New',
        description: 'd',
        overview: 'o',
        system_instructions: 's',
        initial_prompt: 'p',
        teaching_objectives: 't',
      };
      service.createScenario(data).subscribe();
      const req = httpTesting.expectOne(`${baseUrl}/scenarios`);
      expect(req.request.method).toBe('POST');
      req.flush({ id: 1, ...data });
    });

    it('updateScenario should PUT /scenarios/:id', () => {
      service.updateScenario(1, { name: 'Updated' }).subscribe();
      const req = httpTesting.expectOne(`${baseUrl}/scenarios/1`);
      expect(req.request.method).toBe('PUT');
      req.flush({ id: 1, name: 'Updated' });
    });

    it('deleteScenario should DELETE /scenarios/:id', () => {
      service.deleteScenario(1).subscribe();
      const req = httpTesting.expectOne(`${baseUrl}/scenarios/1`);
      expect(req.request.method).toBe('DELETE');
      req.flush({ message: 'deleted' });
    });
  });

  // ========== Feedback Methods ==========

  describe('Feedback methods', () => {
    it('createFeedbackResource should GET /feedback', async () => {
      const resource = TestBed.runInInjectionContext(() => service.createFeedbackResource());
      TestBed.tick();
      const req = httpTesting.expectOne(`${baseUrl}/feedback`);
      expect(req.request.method).toBe('GET');
      req.flush([]);
      await TestBed.inject(ApplicationRef).whenStable();
      expect(resource.value()).toEqual([]);
    });

    it('createFeedback should POST /feedback', () => {
      const data = {
        feedback_type: 'inline' as const,
        scenario_id: 1,
        objective: 'o',
        instructions: 'i',
        constraints: 'c',
        context: 'ctx',
      };
      service.createFeedback(data).subscribe();
      const req = httpTesting.expectOne(`${baseUrl}/feedback`);
      expect(req.request.method).toBe('POST');
      req.flush({ id: 1, ...data });
    });

    it('updateFeedback should PUT /feedback/:id', () => {
      service.updateFeedback(1, { objective: 'updated' }).subscribe();
      const req = httpTesting.expectOne(`${baseUrl}/feedback/1`);
      expect(req.request.method).toBe('PUT');
      req.flush({ id: 1, objective: 'updated' });
    });

    it('deleteFeedback should DELETE /feedback/:id', () => {
      service.deleteFeedback(1).subscribe();
      const req = httpTesting.expectOne(`${baseUrl}/feedback/1`);
      expect(req.request.method).toBe('DELETE');
      req.flush({ message: 'deleted' });
    });
  });
});
