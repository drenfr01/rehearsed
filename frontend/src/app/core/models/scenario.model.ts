export interface Scenario {
  id: number;
  name: string;
  description: string;
  overview: string;
  system_instructions: string;
  initial_prompt: string;
  teaching_objectives: string;
  whiteboard_enabled?: boolean;
  in_the_moment_feedback_enabled?: boolean;
  initial_whiteboard_state?: Record<string, unknown> | null;
  representation_rules?: string | null;
  created_at?: string;
  owner_id?: number | null;
  is_global?: boolean;
}

export interface ScenarioCreate {
  name: string;
  description: string;
  overview: string;
  system_instructions: string;
  initial_prompt: string;
  teaching_objectives: string;
  whiteboard_enabled?: boolean;
  in_the_moment_feedback_enabled?: boolean;
  initial_whiteboard_state?: Record<string, unknown> | null;
  representation_rules?: string | null;
}

export interface ScenarioUpdate {
  name?: string;
  description?: string;
  overview?: string;
  system_instructions?: string;
  initial_prompt?: string;
  teaching_objectives?: string;
  whiteboard_enabled?: boolean;
  in_the_moment_feedback_enabled?: boolean;
  initial_whiteboard_state?: Record<string, unknown> | null;
  representation_rules?: string | null;
}
