import test from 'node:test';
import assert from 'node:assert/strict';
import { applyRun, createChatRequestGate, mergeChatDelta, terminalPrefix } from '../src/chat-state.ts';

const chat = {
  chat_id: 'chat-a', knowledge_base_id: 'kb-a', snapshot_id: 'snap-a',
  created_at: '2026-01-01', active: false, can_continue: true, turns: [],
};

function run(status, id = 'run-a', chatId = chat.chat_id) {
  return {
    run_id: id,
    request: { input: { question: 'question', chat_id: chatId, snapshot_id: chat.snapshot_id } },
    execution_status: status, stage: status, outcome: null, query_result: null,
    runner_available: true,
  };
}

test('poll started before send cannot overwrite submitted state', () => {
  const gate = createChatRequestGate();
  const oldPoll = gate.beginRead();
  const send = gate.beginMutation();
  assert.equal(gate.isCurrent(oldPoll), false);
  assert.equal(gate.beginRead(), null);
  assert.equal(gate.beginMutation(), null);
  assert.equal(gate.invalidate(), false);
  assert.equal(gate.isCurrent(send), true);
  assert.equal(gate.finishMutation(send), true);
  assert.equal(gate.isCurrent(send), false);
  assert.equal(gate.isCurrent(gate.beginRead()), true);
});

test('cancel invalidates outstanding running poll, including same turn count', () => {
  const gate = createChatRequestGate();
  const runningPoll = gate.beginRead();
  const cancel = gate.beginMutation();
  const running = applyRun(chat, run('running'));
  const cancelled = applyRun(running, run('cancel_requested'));
  assert.equal(gate.isCurrent(runningPoll), false);
  assert.equal(cancelled.turns.length, 1);
  assert.equal(cancelled.turns[0].execution_status, 'cancel_requested');
  assert.equal(gate.finishMutation(cancel), true);
});

test('switch and unmount invalidate previous callbacks', () => {
  const gate = createChatRequestGate();
  const a = gate.beginRead();
  assert.equal(gate.invalidate(), true);
  const b = gate.beginRead();
  assert.equal(gate.isCurrent(a), false);
  assert.equal(gate.isCurrent(b), true);
  const mutation = gate.beginMutation();
  gate.reset();
  assert.equal(gate.isCurrent(mutation), false);
  assert.equal(gate.finishMutation(mutation), false);
  assert.notEqual(gate.beginRead(), null);
});

test('latest GET wins even if responses arrive in opposite order', () => {
  const gate = createChatRequestGate();
  const first = gate.beginRead();
  const second = gate.beginRead();
  assert.equal(gate.isCurrent(second), true);
  assert.equal(gate.isCurrent(first), false);
});

test('successful submission is shown without waiting for a GET', () => {
  const queued = applyRun(chat, run('queued'));
  assert.equal(queued.active, true);
  assert.equal(queued.can_continue, false);
  assert.equal(queued.turns.length, 1);
  assert.equal(queued.turns[0].request.input.question, 'question');
  const retry = applyRun(queued, run('queued'));
  assert.equal(retry.turns.length, 1);
});

test('cancel and terminal POST clear previews and never regress terminal state', () => {
  const running = applyRun(chat, run('running'));
  running.turns[0].preview = 'partial';
  const finished = applyRun(running, run('cancelled'));
  assert.equal(finished.active, false);
  assert.equal(finished.turns[0].preview, '');
  assert.equal(finished.can_continue, false);
  assert.equal(applyRun(finished, run('running')), finished);
});

test('idempotent retry of earlier turn and unrelated chat are ignored', () => {
  const first = applyRun(chat, run('completed'));
  const second = applyRun(first, run('running', 'run-b'));
  assert.equal(second.turns.length, 2);
  assert.equal(applyRun(second, run('completed')), second);
  assert.equal(applyRun(second, run('queued', 'run-c', 'chat-b')), second);
});


test('delta preserves confirmed terminal history and replaces active preview', () => {
  const first = applyRun(chat, run('completed'));
  const second = applyRun(first, run('running', 'run-b'));
  assert.equal(terminalPrefix(second), 1);
  const delta = {...second, after_turn: 1, turn_count: 2,
    turns: [{...second.turns[1], preview: 'new preview'}]};
  const merged = mergeChatDelta(second, delta);
  assert.equal(merged.turns[0], second.turns[0]);
  assert.equal(merged.turns[1].preview, 'new preview');
  assert.throws(() => mergeChatDelta(null, delta));
  assert.throws(() => mergeChatDelta(second, {...delta, turn_count: 3}));
  assert.throws(() => mergeChatDelta(second, {...delta, chat_id: 'different'}));
  const complete = {...merged, after_turn: 1, turn_count: 2,
    turns: [{...merged.turns[1], execution_status: 'completed', preview: ''}]};
  const finished = mergeChatDelta(merged, complete);
  assert.equal(terminalPrefix(finished), 2);
  assert.equal(mergeChatDelta(finished, {...complete, after_turn: 2, turns: []}).turns.length, 2);
});
