import { HttpClient, HttpParams, HttpResourceRef, httpResource } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import {
  AgentCreate,
  AgentPersonalityCreate,
  AgentPersonalityResponse,
  AgentPersonalityUpdate,
  AgentResponse,
  AgentUpdate,
  AgentVoiceResponse,
  AvatarResponse,
  CustomVoiceCreateRequest,
  CustomVoiceCreateResponse,
  DeleteAgentPersonalityResponse,
  DeleteAgentResponse,
  DeleteAgentVoiceResponse,
  DeleteFeedbackResponse,
  DeleteScenarioResponse,
  DeleteUserResponse,
  FeedbackCreate,
  FeedbackResponse,
  FeedbackUpdate,
  ScenarioAdminResponse,
  ScenarioCreateRequest,
  ScenarioUpdateRequest,
  UserCreateWritable,
  UserResponse,
  VoicePreviewRequest,
  VoicePreviewResponse,
} from '@core/api';
import { environment } from '../../../environments/environment';

@Injectable({
  providedIn: 'root',
})
export class AdminService {
  private readonly httpClient = inject(HttpClient);
  private readonly baseUrl = `${environment.baseUrl}/api/v1/admin`;

  // ========== User Methods ==========

  /** Create a reactive resource for all users in the system. */
  createUsersResource(): HttpResourceRef<UserResponse[]> {
    return httpResource<UserResponse[]>(() => `${this.baseUrl}/users`, { defaultValue: [] });
  }

  /** Create a reactive resource for all users pending approval. */
  createPendingUsersResource(): HttpResourceRef<UserResponse[]> {
    return httpResource<UserResponse[]>(() => `${this.baseUrl}/users/pending`, {
      defaultValue: [],
    });
  }

  /** Create a new user. */
  createUser(userData: UserCreateWritable): Observable<UserResponse> {
    return this.httpClient.post<UserResponse>(`${this.baseUrl}/users`, userData);
  }

  /** Update a user's email and/or admin status. */
  updateUser(userId: number, email?: string, isAdmin?: boolean): Observable<UserResponse> {
    let params = new HttpParams();
    if (email !== undefined) {
      params = params.set('email', email);
    }
    if (isAdmin !== undefined) {
      params = params.set('is_admin', isAdmin.toString());
    }
    return this.httpClient.put<UserResponse>(`${this.baseUrl}/users/${userId}`, null, { params });
  }

  /** Delete a user. */
  deleteUser(userId: number): Observable<DeleteUserResponse> {
    return this.httpClient.delete<DeleteUserResponse>(`${this.baseUrl}/users/${userId}`);
  }

  /** Approve a pending user. */
  approveUser(userId: number): Observable<UserResponse> {
    return this.httpClient.post<UserResponse>(`${this.baseUrl}/users/${userId}/approve`, {});
  }

  /** Reject a pending user (deletes the user). */
  rejectUser(userId: number): Observable<DeleteUserResponse> {
    return this.httpClient.post<DeleteUserResponse>(`${this.baseUrl}/users/${userId}/reject`, {});
  }

  // ========== AgentPersonality Methods ==========

  /** Create a reactive resource for all agent personalities. */
  createAgentPersonalitiesResource(): HttpResourceRef<AgentPersonalityResponse[]> {
    return httpResource<AgentPersonalityResponse[]>(() => `${this.baseUrl}/agent-personalities`, {
      defaultValue: [],
    });
  }

  /** Create a new agent personality. */
  createAgentPersonality(
    personalityData: AgentPersonalityCreate,
  ): Observable<AgentPersonalityResponse> {
    return this.httpClient.post<AgentPersonalityResponse>(
      `${this.baseUrl}/agent-personalities`,
      personalityData,
    );
  }

  /** Update an agent personality. */
  updateAgentPersonality(
    personalityId: number,
    personalityData: AgentPersonalityUpdate,
  ): Observable<AgentPersonalityResponse> {
    return this.httpClient.put<AgentPersonalityResponse>(
      `${this.baseUrl}/agent-personalities/${personalityId}`,
      personalityData,
    );
  }

  /** Delete an agent personality. */
  deleteAgentPersonality(personalityId: number): Observable<DeleteAgentPersonalityResponse> {
    return this.httpClient.delete<DeleteAgentPersonalityResponse>(
      `${this.baseUrl}/agent-personalities/${personalityId}`,
    );
  }

  // ========== Avatar Methods ==========

  /** Create a reactive resource for available avatars. */
  createAvatarsResource(): HttpResourceRef<AvatarResponse[]> {
    return httpResource<AvatarResponse[]>(() => `${environment.baseUrl}/api/v1/avatars`, {
      defaultValue: [],
    });
  }

  // ========== Agent Methods ==========

  /** Create a reactive resource for all agents. */
  createAgentsResource(): HttpResourceRef<AgentResponse[]> {
    return httpResource<AgentResponse[]>(() => `${this.baseUrl}/agents`, { defaultValue: [] });
  }

  /** Create a new agent. */
  createAgent(agentData: AgentCreate): Observable<AgentResponse> {
    return this.httpClient.post<AgentResponse>(`${this.baseUrl}/agents`, agentData);
  }

  /** Update an agent. */
  updateAgent(agentId: string, agentData: AgentUpdate): Observable<AgentResponse> {
    return this.httpClient.put<AgentResponse>(`${this.baseUrl}/agents/${agentId}`, agentData);
  }

  /** Delete an agent. */
  deleteAgent(agentId: string): Observable<DeleteAgentResponse> {
    return this.httpClient.delete<DeleteAgentResponse>(`${this.baseUrl}/agents/${agentId}`);
  }

  // ========== Scenario Methods ==========

  /** Create a reactive resource for all scenarios. */
  createScenariosResource(): HttpResourceRef<ScenarioAdminResponse[]> {
    return httpResource<ScenarioAdminResponse[]>(() => `${this.baseUrl}/scenarios`, {
      defaultValue: [],
    });
  }

  /** Create a new scenario. */
  createScenario(scenarioData: ScenarioCreateRequest): Observable<ScenarioAdminResponse> {
    return this.httpClient.post<ScenarioAdminResponse>(`${this.baseUrl}/scenarios`, scenarioData);
  }

  /** Update a scenario. */
  updateScenario(
    scenarioId: number,
    scenarioData: ScenarioUpdateRequest,
  ): Observable<ScenarioAdminResponse> {
    return this.httpClient.put<ScenarioAdminResponse>(
      `${this.baseUrl}/scenarios/${scenarioId}`,
      scenarioData,
    );
  }

  /** Delete a scenario. */
  deleteScenario(scenarioId: number): Observable<DeleteScenarioResponse> {
    return this.httpClient.delete<DeleteScenarioResponse>(
      `${this.baseUrl}/scenarios/${scenarioId}`,
    );
  }

  // ========== Feedback Methods ==========

  /** Create a reactive resource for all feedback configurations. */
  createFeedbackResource(): HttpResourceRef<FeedbackResponse[]> {
    return httpResource<FeedbackResponse[]>(() => `${this.baseUrl}/feedback`, {
      defaultValue: [],
    });
  }

  /** Create a new feedback configuration. */
  createFeedback(feedbackData: FeedbackCreate): Observable<FeedbackResponse> {
    return this.httpClient.post<FeedbackResponse>(`${this.baseUrl}/feedback`, feedbackData);
  }

  /** Update a feedback configuration. */
  updateFeedback(feedbackId: number, feedbackData: FeedbackUpdate): Observable<FeedbackResponse> {
    return this.httpClient.put<FeedbackResponse>(
      `${this.baseUrl}/feedback/${feedbackId}`,
      feedbackData,
    );
  }

  /** Delete a feedback configuration. */
  deleteFeedback(feedbackId: number): Observable<DeleteFeedbackResponse> {
    return this.httpClient.delete<DeleteFeedbackResponse>(`${this.baseUrl}/feedback/${feedbackId}`);
  }

  // ========== Voice Persona Methods ==========

  /** Create a reactive resource for all prebuilt and custom agent voices. */
  createVoicesResource(): HttpResourceRef<AgentVoiceResponse[]> {
    return httpResource<AgentVoiceResponse[]>(() => `${this.baseUrl}/voices`, {
      defaultValue: [],
    });
  }

  /** Design or remix a persistent custom voice persona via Vertex AI. */
  createCustomVoice(data: CustomVoiceCreateRequest): Observable<CustomVoiceCreateResponse> {
    return this.httpClient.post<CustomVoiceCreateResponse>(`${this.baseUrl}/voices`, data);
  }

  /** Synthesize a short classroom audition clip for a prebuilt or custom voice. */
  previewVoice(voiceId: number, data: VoicePreviewRequest): Observable<VoicePreviewResponse> {
    return this.httpClient.post<VoicePreviewResponse>(
      `${this.baseUrl}/voices/${voiceId}/preview`,
      data,
    );
  }

  /** Delete an unreferenced custom voice persona. */
  deleteCustomVoice(voiceId: number): Observable<DeleteAgentVoiceResponse> {
    return this.httpClient.delete<DeleteAgentVoiceResponse>(`${this.baseUrl}/voices/${voiceId}`);
  }
}
