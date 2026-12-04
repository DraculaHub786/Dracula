import type { AgentState } from './protocol';
import { RUN_STATES } from './protocol';

/** What the orb can show: the agent's own states, plus the two the Core adds. */
export type Visual = AgentState | 'listening' | 'offline';

/**
 * Which state the orb should show, by the precedence `jarvis.dracula.orb.controller` names.
 *
 * Order, highest first:
 *
 *   offline (the core is not reachable)
 *     > run states (thinking / acting / awaiting_approval)
 *       > handoff
 *         > speaking
 *           > listening
 *             > the agent's own state (idle, success, error)
 *
 * Each step is load-bearing:
 *
 * - A **run** outranks the microphone. `voice.active` is true while a follow-up window is open and a
 *   run opens one itself, so checking `hearing` first made the orb flip to LISTENING mid-run and
 *   claim the assistant had stopped working. That was a real bug.
 * - **Handoff** outranks speech: "your turn" is a request the user must act on, and a clip finishing
 *   must not hide it.
 * - **Speaking** outranks listening: the microphone can be open during the reply's follow-up window,
 *   and the reply is the thing happening.
 *
 * This function is the mirror of the Python controller, and a test pins each rule, because the two
 * drifting apart is silent - both keep rendering something plausible.
 */
export function coreVisual(
  conn: 'connecting' | 'online' | 'offline' | 'rejected',
  agent: AgentState,
  hearing: boolean,
  listening: boolean,
): Visual {
  if (conn !== 'online') return 'offline';
  if (RUN_STATES.has(agent)) return agent;
  if (agent === 'handoff') return 'handoff';
  if (agent === 'speaking') return 'speaking';
  if (hearing) return 'listening';
  if (agent === 'idle' && listening) return 'listening';
  return agent;
}
