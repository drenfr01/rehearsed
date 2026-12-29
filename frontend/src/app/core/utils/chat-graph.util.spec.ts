import {
  applyStudentResponseToMessages,
  applyTextDeltaToMessages,
  markMessageHasAudio,
  removeTurnMessages,
  stripAudioForStorage,
  toSseTurnEvent,
} from './chat-graph.util';

describe('chat-graph.util', () => {
  it('merges streamed deltas and replaces with authoritative student_response', () => {
    let messages = applyTextDeltaToMessages([], { turn_id: 't1', delta: 'Hi ' });
    messages = applyTextDeltaToMessages(messages, { turn_id: 't1', delta: 'there!' });
    expect(messages.length).toBe(1);
    expect(messages[0].content).toBe('Hi there!');

    messages = applyStudentResponseToMessages(messages, {
      turn_id: 't1',
      student_id: 's1',
      student_name: 'Maya',
      text: 'Hi there!',
    });
    expect(messages[0].student_name).toBe('Maya');

    messages = markMessageHasAudio(messages, 't1');
    expect(messages[0].has_audio).toBeTrue();

    expect(removeTurnMessages(messages, 't1')).toEqual([]);
  });

  it('strips raw base64 audio before storage while keeping has_audio flag', () => {
    const stripped = stripAudioForStorage([
      { role: 'assistant', content: 'Hello', turn_id: 't1', audio_base64: 'abc' },
    ]);
    expect(stripped[0].audio_base64).toBeUndefined();
    expect(stripped[0].has_audio).toBeTrue();
  });

  it('narrows only known SSE event names with object payloads', () => {
    expect(toSseTurnEvent('done', { turn_id: 't1', status: 'completed' })).toEqual({
      event: 'done',
      data: { turn_id: 't1', status: 'completed' },
    });
    expect(toSseTurnEvent('unknown', { turn_id: 't1' })).toBeNull();
    expect(toSseTurnEvent('done', 'not-an-object')).toBeNull();
  });
});
