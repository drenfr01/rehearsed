import { FormControl, FormGroup, NonNullableFormBuilder, Validators } from '@angular/forms';
import { AgentCreate, FeedbackCreate, FeedbackType } from '@core/api';

type CreateUserForm = FormGroup<{
  email: FormControl<string>;
  password: FormControl<string>;
}>;

type CreateScenarioForm = FormGroup<{
  name: FormControl<string>;
  description: FormControl<string>;
  overview: FormControl<string>;
  system_instructions: FormControl<string>;
  initial_prompt: FormControl<string>;
  teaching_objectives: FormControl<string>;
}>;

type CreatePersonalityForm = FormGroup<{
  name: FormControl<string>;
  personality_description: FormControl<string>;
}>;

type CreateFeedbackForm = FormGroup<{
  feedback_type: FormControl<FeedbackType>;
  scenario_id: FormControl<number | null>;
  objective: FormControl<string>;
  instructions: FormControl<string>;
  constraints: FormControl<string>;
  context: FormControl<string>;
  output_format: FormControl<string>;
}>;

interface BaseAgentControls {
  id: FormControl<string>;
  name: FormControl<string>;
  scenario_id: FormControl<number | null>;
  agent_personality_id: FormControl<number | null>;
  voice: FormControl<string>;
  display_text_color: FormControl<string>;
  objective: FormControl<string>;
  instructions: FormControl<string>;
  constraints: FormControl<string>;
  context: FormControl<string>;
}

type UserAgentForm = FormGroup<BaseAgentControls>;
type AdminAgentForm = FormGroup<BaseAgentControls & { avatar_gcs_uri: FormControl<string> }>;

/** Build a strongly typed admin user creation form matching `UserCreateWritable`. */
export function buildCreateUserForm(fb: NonNullableFormBuilder): CreateUserForm {
  return fb.group({
    email: ['', [Validators.required, Validators.email]],
    password: ['', [Validators.required, Validators.minLength(8)]],
  });
}

/** Build a strongly typed scenario creation form matching `ScenarioCreateRequest`. */
export function buildCreateScenarioForm(fb: NonNullableFormBuilder): CreateScenarioForm {
  return fb.group({
    name: ['', [Validators.required, Validators.minLength(2)]],
    description: ['', [Validators.required, Validators.minLength(10)]],
    overview: ['', [Validators.required, Validators.minLength(10)]],
    system_instructions: ['', [Validators.required, Validators.minLength(10)]],
    initial_prompt: ['', [Validators.required, Validators.minLength(5)]],
    teaching_objectives: ['', [Validators.required, Validators.minLength(5)]],
  });
}

/** Build a strongly typed personality creation form matching `AgentPersonalityCreate`. */
export function buildCreatePersonalityForm(fb: NonNullableFormBuilder): CreatePersonalityForm {
  return fb.group({
    name: ['', [Validators.required, Validators.minLength(2)]],
    personality_description: ['', [Validators.required, Validators.minLength(10)]],
  });
}

/** Build a strongly typed feedback creation form. */
export function buildCreateFeedbackForm(fb: NonNullableFormBuilder): CreateFeedbackForm {
  return fb.group({
    feedback_type: fb.control<FeedbackType>('inline', [Validators.required]),
    scenario_id: fb.control<number | null>(null, [Validators.required]),
    objective: ['', [Validators.required, Validators.minLength(1)]],
    instructions: ['', [Validators.required, Validators.minLength(1)]],
    constraints: ['', [Validators.required, Validators.minLength(1)]],
    context: ['', [Validators.required, Validators.minLength(1)]],
    output_format: [''],
  });
}

/** Convert a feedback form to `FeedbackCreate`, or `null` when `scenario_id` is unset. */
export function toFeedbackCreatePayload(form: CreateFeedbackForm): FeedbackCreate | null {
  const raw = form.getRawValue();
  if (raw.scenario_id === null) return null;
  return {
    ...raw,
    scenario_id: raw.scenario_id,
  };
}

/** Build a strongly typed agent creation form, optionally including `avatar_gcs_uri`. */
export function buildCreateAgentForm(
  fb: NonNullableFormBuilder,
  includeAvatar: true,
): AdminAgentForm;
export function buildCreateAgentForm(
  fb: NonNullableFormBuilder,
  includeAvatar: false,
): UserAgentForm;
export function buildCreateAgentForm(
  fb: NonNullableFormBuilder,
  includeAvatar: boolean,
): AdminAgentForm | UserAgentForm {
  const baseControls = {
    id: ['', [Validators.required, Validators.minLength(2)]],
    name: ['', [Validators.required, Validators.minLength(2)]],
    scenario_id: fb.control<number | null>(null, [Validators.required]),
    agent_personality_id: fb.control<number | null>(null, [Validators.required]),
    voice: [''],
    display_text_color: [''],
    objective: [''],
    instructions: [''],
    constraints: [''],
    context: [''],
  };
  if (includeAvatar) {
    return fb.group({
      ...baseControls,
      avatar_gcs_uri: [''],
    });
  }
  return fb.group(baseControls);
}

/** Convert an agent form to `AgentCreate`, or `null` when required foreign keys are unset. */
export function toAgentCreatePayload(form: AdminAgentForm, includeAvatar: true): AgentCreate | null;
export function toAgentCreatePayload(form: UserAgentForm, includeAvatar: false): AgentCreate | null;
export function toAgentCreatePayload(
  form: AdminAgentForm | UserAgentForm,
  includeAvatar: boolean,
): AgentCreate | null {
  const raw = form.getRawValue();
  if (raw.scenario_id === null || raw.agent_personality_id === null) return null;
  const payload: AgentCreate = {
    id: raw.id,
    name: raw.name,
    scenario_id: raw.scenario_id,
    agent_personality_id: raw.agent_personality_id,
    voice: raw.voice,
    display_text_color: raw.display_text_color,
    objective: raw.objective,
    instructions: raw.instructions,
    constraints: raw.constraints,
    context: raw.context,
  };
  if (includeAvatar && 'avatar_gcs_uri' in raw && typeof raw.avatar_gcs_uri === 'string') {
    payload.avatar_gcs_uri = raw.avatar_gcs_uri;
  }
  return payload;
}
