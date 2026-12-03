import type { ChatSession, QueryRun } from './api';

// An old poll must never overwrite the response to a newer user action.
// All state-changing operations invalidate pending reads synchronously.
export function createChatRequestGate() {
  let generation = 0;
  let busy = false;
  return {
    invalidate() {
      if (busy) return false;
      generation += 1;
      return true;
    },
    beginRead() {
      if (busy) return null;
      generation += 1;
      return generation;
    },
    beginMutation() {
      if (busy) return null;
      busy = true;
      generation += 1;
      return generation;
    },
    isCurrent(ticket: number) {
      return ticket === generation;
    },
    finishMutation(ticket: number) {
      if (ticket !== generation || !busy) return false;
      busy = false;
      // Invalidate every callback belonging to the finished mutation.
      generation += 1;
      return true;
    },
    reset() {
      generation += 1;
      busy = false;
    },
  };
}

const terminal = new Set<QueryRun['execution_status']>(['completed', 'failed', 'cancelled', 'interrupted']);

export function isTerminal(status: QueryRun['execution_status']) {
  return terminal.has(status);
}

// Immediately reflect the authoritative POST response, even if a subsequent
// GET fails. The next poll will replace this with the persisted Chat session.
export function applyRun(chat: ChatSession, run: QueryRun): ChatSession {
  if (run.request.input.chat_id !== chat.chat_id ||
      run.request.input.snapshot_id !== chat.snapshot_id) return chat;
  const existing = chat.turns.find(turn => turn.run_id === run.run_id);
  // An idempotent retry may refer to a past turn, not the newest question.
  if (existing && chat.turns.at(-1)?.run_id !== run.run_id) return chat;
  if (existing && isTerminal(existing.execution_status)) return chat;
  const done = isTerminal(run.execution_status);
  const next = {
    ...run,
    turn: existing?.turn ?? chat.turns.length + 1,
    preview: done ? '' : existing?.preview ?? '',
    failure_message: existing?.failure_message ?? null,
  };
  return {
    ...chat,
    active: !done,
    // Only a GET can confirm a durable ACP session after completion.
    can_continue: false,
    runner_available: run.runner_available,
    turns: existing
      ? chat.turns.map(turn => turn.run_id === run.run_id ? next : turn)
      : [...chat.turns, next],
  };
}
