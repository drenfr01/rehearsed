export type AgentType =
  | 'student_agent'
  | 'student_choice_agent'
  | 'voice_ingress'
  | 'inline_feedback'
  | 'summary_feedback';

export type ThinkingLevel = 'minimal' | 'low' | 'medium' | 'high' | 'xhigh';

export interface LlmModel {
  id: number;
  name: string;
  allowed_thinking_levels: ThinkingLevel[];
}

export interface AgentLlmConfig {
  agent_type: AgentType;
  llm_model_id: number;
  llm_model_name: string;
  thinking_level: ThinkingLevel;
}

export interface AgentLlmConfigUpdate {
  agent_type: AgentType;
  llm_model_id: number;
  thinking_level?: ThinkingLevel;
}
