import { HttpClient, HttpResourceRef, httpResource } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { AgentLlmConfigResponse, AgentLlmConfigUpdateRequest, LlmModelResponse } from '@core/api';
import { environment } from '../../../environments/environment';

@Injectable({
  providedIn: 'root',
})
export class LlmConfigService {
  private readonly httpClient = inject(HttpClient);
  private readonly baseUrl = `${environment.baseUrl}/api/v1`;

  createLlmModelsResource(): HttpResourceRef<LlmModelResponse[]> {
    return httpResource<LlmModelResponse[]>(() => `${this.baseUrl}/llm-models`, {
      defaultValue: [],
    });
  }

  createAgentLlmConfigsResource(): HttpResourceRef<AgentLlmConfigResponse[]> {
    return httpResource<AgentLlmConfigResponse[]>(() => `${this.baseUrl}/llm-config`, {
      defaultValue: [],
    });
  }

  updateAgentLlmConfig(update: AgentLlmConfigUpdateRequest): Observable<AgentLlmConfigResponse> {
    return this.httpClient.post<AgentLlmConfigResponse>(`${this.baseUrl}/llm-config`, update);
  }
}
