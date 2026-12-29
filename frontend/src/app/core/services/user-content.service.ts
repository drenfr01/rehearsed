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
  DeleteAgentPersonalityResponse,
  DeleteAgentResponse,
  DeleteFeedbackResponse,
  DeleteScenarioResponse,
  FeedbackCreate,
  FeedbackResponse,
  FeedbackUpdate,
  ScenarioAdminResponse,
  ScenarioCreateRequest,
  ScenarioUpdateRequest,
} from '@core/api';
import { environment } from '../../../environments/environment';

@Injectable({
  providedIn: 'root',
})
export class UserContentService {
  private readonly httpClient = inject(HttpClient);
  private readonly baseUrl = `${environment.baseUrl}/api/v1/user-content`;

  // ========== Scenario Methods ==========

  /** Create a reactive resource for the user's local scenarios. */
  createMyScenariosResource(): HttpResourceRef<ScenarioAdminResponse[]> {
    return httpResource<ScenarioAdminResponse[]>(() => `${this.baseUrl}/scenarios`, {
      defaultValue: [],
    });
  }

  /** Create a new local scenario. */
  createScenario(scenarioData: ScenarioCreateRequest): Observable<ScenarioAdminResponse> {
    return this.httpClient.post<ScenarioAdminResponse>(`${this.baseUrl}/scenarios`, scenarioData);
  }

  /** Update a local scenario. */
  updateScenario(
    scenarioId: number,
    scenarioData: ScenarioUpdateRequest,
  ): Observable<ScenarioAdminResponse> {
    return this.httpClient.put<ScenarioAdminResponse>(
      `${this.baseUrl}/scenarios/${scenarioId}`,
      scenarioData,
    );
  }

  /** Delete a local scenario. */
  deleteScenario(scenarioId: number): Observable<DeleteScenarioResponse> {
    return this.httpClient.delete<DeleteScenarioResponse>(
      `${this.baseUrl}/scenarios/${scenarioId}`,
    );
  }

  /** Copy a global scenario to the user's local scenarios. */
  copyGlobalScenario(scenarioId: number): Observable<ScenarioAdminResponse> {
    return this.httpClient.post<ScenarioAdminResponse>(
      `${this.baseUrl}/scenarios/${scenarioId}/copy`,
      {},
    );
  }

  // ========== AgentPersonality Methods ==========

  /** Create a reactive resource for the user's local agent personalities. */
  createMyAgentPersonalitiesResource(): HttpResourceRef<AgentPersonalityResponse[]> {
    return httpResource<AgentPersonalityResponse[]>(() => `${this.baseUrl}/agent-personalities`, {
      defaultValue: [],
    });
  }

  /** Create a new local agent personality. */
  createAgentPersonality(
    personalityData: AgentPersonalityCreate,
  ): Observable<AgentPersonalityResponse> {
    return this.httpClient.post<AgentPersonalityResponse>(
      `${this.baseUrl}/agent-personalities`,
      personalityData,
    );
  }

  /** Update a local agent personality. */
  updateAgentPersonality(
    personalityId: number,
    personalityData: AgentPersonalityUpdate,
  ): Observable<AgentPersonalityResponse> {
    return this.httpClient.put<AgentPersonalityResponse>(
      `${this.baseUrl}/agent-personalities/${personalityId}`,
      personalityData,
    );
  }

  /** Delete a local agent personality. */
  deleteAgentPersonality(personalityId: number): Observable<DeleteAgentPersonalityResponse> {
    return this.httpClient.delete<DeleteAgentPersonalityResponse>(
      `${this.baseUrl}/agent-personalities/${personalityId}`,
    );
  }

  /** Copy a global agent personality to the user's local personalities. */
  copyGlobalAgentPersonality(personalityId: number): Observable<AgentPersonalityResponse> {
    return this.httpClient.post<AgentPersonalityResponse>(
      `${this.baseUrl}/agent-personalities/${personalityId}/copy`,
      {},
    );
  }

  // ========== AgentVoice Methods ==========

  /** Create a reactive resource for available agent voices. */
  createAgentVoicesResource(): HttpResourceRef<AgentVoiceResponse[]> {
    return httpResource<AgentVoiceResponse[]>(() => `${this.baseUrl}/agent-voices`, {
      defaultValue: [],
    });
  }

  // ========== Agent Methods ==========

  /** Create a reactive resource for the user's local agents. */
  createMyAgentsResource(): HttpResourceRef<AgentResponse[]> {
    return httpResource<AgentResponse[]>(() => `${this.baseUrl}/agents`, { defaultValue: [] });
  }

  /** Create a new local agent. */
  createAgent(agentData: AgentCreate): Observable<AgentResponse> {
    return this.httpClient.post<AgentResponse>(`${this.baseUrl}/agents`, agentData);
  }

  /** Update a local agent. */
  updateAgent(agentId: string, agentData: AgentUpdate): Observable<AgentResponse> {
    return this.httpClient.put<AgentResponse>(`${this.baseUrl}/agents/${agentId}`, agentData);
  }

  /** Delete a local agent. */
  deleteAgent(agentId: string): Observable<DeleteAgentResponse> {
    return this.httpClient.delete<DeleteAgentResponse>(`${this.baseUrl}/agents/${agentId}`);
  }

  /** Copy a global agent to the user's local agents. */
  copyGlobalAgent(agentId: string, targetScenarioId: number): Observable<AgentResponse> {
    const params = new HttpParams().set('target_scenario_id', targetScenarioId.toString());
    return this.httpClient.post<AgentResponse>(
      `${this.baseUrl}/agents/${agentId}/copy`,
      {},
      { params },
    );
  }

  // ========== Feedback Methods ==========

  /** Create a reactive resource for the user's local feedback configurations. */
  createMyFeedbackResource(): HttpResourceRef<FeedbackResponse[]> {
    return httpResource<FeedbackResponse[]>(() => `${this.baseUrl}/feedback`, {
      defaultValue: [],
    });
  }

  /** Create a new local feedback configuration. */
  createFeedback(feedbackData: FeedbackCreate): Observable<FeedbackResponse> {
    return this.httpClient.post<FeedbackResponse>(`${this.baseUrl}/feedback`, feedbackData);
  }

  /** Update a local feedback configuration. */
  updateFeedback(feedbackId: number, feedbackData: FeedbackUpdate): Observable<FeedbackResponse> {
    return this.httpClient.put<FeedbackResponse>(
      `${this.baseUrl}/feedback/${feedbackId}`,
      feedbackData,
    );
  }

  /** Delete a local feedback configuration. */
  deleteFeedback(feedbackId: number): Observable<DeleteFeedbackResponse> {
    return this.httpClient.delete<DeleteFeedbackResponse>(`${this.baseUrl}/feedback/${feedbackId}`);
  }

  /** Copy a global feedback configuration to the user's local feedback. */
  copyGlobalFeedback(feedbackId: number): Observable<FeedbackResponse> {
    return this.httpClient.post<FeedbackResponse>(
      `${this.baseUrl}/feedback/${feedbackId}/copy`,
      {},
    );
  }
}
