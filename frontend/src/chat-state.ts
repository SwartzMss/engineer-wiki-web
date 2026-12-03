import type { ChatDelta, ChatSession, QueryRun } from './api';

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


// Only server-confirmed terminal history is eligible for omission; optimistic
// POST results are deliberately excluded from this cursor.
export function terminalPrefix(chat: ChatSession | null): number {
  if (!chat) return 0;
  let count = 0;
  for (const turn of chat.turns) {
    if (turn.turn !== count + 1 || !isTerminal(turn.execution_status)) break;
    count += 1;
  }
  return count;
}

export function mergeChatDelta(previous: ChatSession | null, delta: ChatDelta): ChatSession {
  const offset = delta.after_turn;
  if (!Number.isInteger(offset) || offset < 0 ||
      (offset > 0 && (!previous || previous.chat_id !== delta.chat_id ||
        previous.snapshot_id !== delta.snapshot_id || terminalPrefix(previous) < offset))) {
    throw new Error('会话增量游标无效');
  }
  const turns = [...(previous?.turns.slice(0, offset) ?? []), ...delta.turns];
  if (turns.length !== delta.turn_count || turns.some((turn, i) => turn.turn !== i + 1)) {
    throw new Error('会话轮次不完整');
  }
  return { ...delta, turns };
}
