import { FormBuilder } from '@angular/forms';
import {
  buildCreateAgentForm,
  buildCreateFeedbackForm,
  buildCreatePersonalityForm,
  buildCreateScenarioForm,
  buildCreateUserForm,
  toAgentCreatePayload,
  toFeedbackCreatePayload,
} from './content-forms.util';

describe('content-forms.util', () => {
  const fb = new FormBuilder().nonNullable;

  it('validates user form and returns typed payload', () => {
    const form = buildCreateUserForm(fb);
    expect(form.valid).toBeFalse();
    form.setValue({ email: 'teacher@example.com', password: 'Password1!' });
    expect(form.valid).toBeTrue();
    expect(form.getRawValue()).toEqual({ email: 'teacher@example.com', password: 'Password1!' });
  });

  it('validates scenario form and returns typed payload', () => {
    const form = buildCreateScenarioForm(fb);
    expect(form.valid).toBeFalse();
    form.setValue({
      name: 'Linear Systems',
      description: 'Compare substitution and elimination methods.',
      overview: 'Detailed scenario overview text.',
      system_instructions: 'Simulate an 8th-grade math class.',
      initial_prompt: 'How do we solve this?',
      teaching_objectives: 'Surface algebraic thinking.',
    });
    expect(form.valid).toBeTrue();
    expect(form.getRawValue().name).toBe('Linear Systems');
  });

  it('validates personality form', () => {
    const form = buildCreatePersonalityForm(fb);
    expect(form.valid).toBeFalse();
    form.setValue({
      name: 'Curious',
      personality_description: 'Always asks thoughtful questions.',
    });
    expect(form.valid).toBeTrue();
  });

  it('returns null from toFeedbackCreatePayload until scenario_id is selected', () => {
    const form = buildCreateFeedbackForm(fb);
    form.patchValue({
      feedback_type: 'summary',
      objective: 'obj',
      instructions: 'inst',
      constraints: 'cons',
      context: 'ctx',
    });
    expect(toFeedbackCreatePayload(form)).toBeNull();

    form.patchValue({ scenario_id: 3 });
    expect(toFeedbackCreatePayload(form)).toEqual({
      feedback_type: 'summary',
      scenario_id: 3,
      objective: 'obj',
      instructions: 'inst',
      constraints: 'cons',
      context: 'ctx',
      output_format: '',
    });
  });

  it('omits avatar_gcs_uri when includeAvatar is false and includes it when true', () => {
    const userForm = buildCreateAgentForm(fb, false);
    userForm.patchValue({
      id: 'a1',
      name: 'Maya',
      scenario_id: 1,
      agent_personality_id: 2,
      voice: 'Aoede',
    });
    const userPayload = toAgentCreatePayload(userForm, false);
    expect(userPayload).toBeTruthy();
    expect('avatar_gcs_uri' in userPayload!).toBeFalse();

    const adminForm = buildCreateAgentForm(fb, true);
    adminForm.patchValue({
      id: 'a2',
      name: 'Leo',
      scenario_id: 1,
      agent_personality_id: 2,
      voice: 'Puck',
      avatar_gcs_uri: 'avatars/leo.png',
    });
    const adminPayload = toAgentCreatePayload(adminForm, true);
    expect(adminPayload?.avatar_gcs_uri).toBe('avatars/leo.png');
  });
});
