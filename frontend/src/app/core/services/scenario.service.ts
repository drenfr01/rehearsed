import { HttpClient, HttpResourceRef, httpResource } from '@angular/common/http';
import { effect, inject, Injectable, signal } from '@angular/core';
import { Observable, tap } from 'rxjs';
import { AgentResponse, ScenarioRequest, ScenarioWithOwnerResponse } from '@core/api';
import { environment } from '../../../environments/environment';

const CURRENT_SCENARIO_KEY = 'rehearsed_current_scenario';

@Injectable({
  providedIn: 'root',
})
export class ScenarioService {
  private readonly httpClient = inject(HttpClient);
  private readonly baseUrl = `${environment.baseUrl}/api/v1/scenario`;
  private readonly currentScenario = signal<ScenarioWithOwnerResponse | null>(
    this.loadCurrentScenarioFromStorage(),
  );
  readonly loadedCurrentScenario = this.currentScenario.asReadonly();

  constructor() {
    // Persist active scenario to localStorage across page reloads.
    effect(() => {
      const scenario = this.currentScenario();
      if (scenario) {
        localStorage.setItem(CURRENT_SCENARIO_KEY, JSON.stringify(scenario));
      } else {
        localStorage.removeItem(CURRENT_SCENARIO_KEY);
      }
    });
  }

  private loadCurrentScenarioFromStorage(): ScenarioWithOwnerResponse | null {
    try {
      const stored = localStorage.getItem(CURRENT_SCENARIO_KEY);
      return stored ? (JSON.parse(stored) as ScenarioWithOwnerResponse) : null;
    } catch (error) {
      console.error('Error loading scenario from localStorage:', error);
      return null;
    }
  }

  createScenariosResource(): HttpResourceRef<ScenarioWithOwnerResponse[]> {
    return httpResource<ScenarioWithOwnerResponse[]>(() => `${this.baseUrl}/get-all`, {
      defaultValue: [],
    });
  }

  createAgentsByScenarioResource(
    scenarioId: () => number | null,
  ): HttpResourceRef<AgentResponse[]> {
    return httpResource<AgentResponse[]>(
      () => {
        const id = scenarioId();
        return id === null ? undefined : `${this.baseUrl}/${id}/agents`;
      },
      { defaultValue: [] },
    );
  }

  setCurrentScenario(scenarioId: number): Observable<ScenarioWithOwnerResponse> {
    const body: ScenarioRequest = { scenario_id: scenarioId };
    return this.httpClient
      .post<ScenarioWithOwnerResponse>(`${this.baseUrl}/set-current-by-id`, body)
      .pipe(
        tap((scenario: ScenarioWithOwnerResponse) => {
          this.currentScenario.set(scenario);
        }),
      );
  }
}
