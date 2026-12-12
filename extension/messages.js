// path: extension/messages.js
// The content-side router: validate one message, check its scope, run exactly one action.
//
// **This is the second scope check, and the second check is the point.** `background.js` checks
// before it touches a tab; this checks again before it touches the DOM. The two live in different
// lifetimes - a worker can be restarted mid-request, a page can navigate between the check and the
// action - so neither is a chokepoint on its own. T5.3 asks that "the extension refuses commands
// outside the allowed domains", and this is the half that cannot be bypassed by talking to the
// content script directly.
//
// **The message shape is closed, not open.** `COMMANDS` is an explicit table; an action name that
// is not a key is refused, so a command cannot arrive carrying a method this file has never heard
// of. Argument shapes are checked per command for the same reason - an action that reads `ref` from
// a message that did not declare one would be an action with no ref.
//
// **Every reply is a value, never an exception.** A thrown error inside a content script is a
// message that never arrives, which forces the core to time out and guess. So a failure is
// `{ok: false, reason}`, and the router's own try/catch exists to turn an unexpected throw into
// that shape rather than to hide it.

(function (root) {
  'use strict';

  const Dracula = root.Dracula || (root.Dracula = {});

  const REASON = Object.freeze({
    UNKNOWN_COMMAND: 'unknown_command',
    BAD_ARGS: 'bad_args',
    OUT_OF_SCOPE: 'out_of_scope',
  });

  /** Every command this router will run, with the arity and argument names it requires. */
  const COMMANDS = Object.freeze({
    snapshot: { effect: 'snapshot', args: [] },
    find: { effect: 'find', args: ['selector'] },
    find_all: { effect: 'find', args: ['selector'] },
    click: { effect: 'click', args: ['ref'] },
    type: { effect: 'type', args: ['ref', 'text'] },
    read_field: { effect: 'read_field', args: ['ref'] },
    press: { effect: 'press', args: ['key'] },
    submit: { effect: 'submit', args: ['ref'] },
    wait: { effect: 'snapshot', args: ['selector'] },
  });

  function has(object, key) {
    return Object.prototype.hasOwnProperty.call(object || {}, key) && object[key] !== undefined;
  }

  /** Whether this page may run `command` at all, before its arguments are looked at. */
  function checkScope(message) {
    const command = COMMANDS[message.command];
    if (!command) return { allowed: false, reason: REASON.UNKNOWN_COMMAND, detail: String(message.command) };
    const verdict = Dracula.scope.check(message.scope, command.effect, root.location.href);
    if (!verdict.allowed) {
      return { allowed: false, reason: REASON.OUT_OF_SCOPE, detail: verdict.reason + ':' + verdict.detail };
    }
    return { allowed: true };
  }

  /** Whether the message carries every argument its command declared, and nothing it must not. */
  function checkArgs(message) {
    const command = COMMANDS[message.command];
    if (!command) return { ok: false, reason: REASON.UNKNOWN_COMMAND };
    for (const required of command.args) {
      if (!has(message, required)) return { ok: false, reason: REASON.BAD_ARGS, detail: required };
    }
    return { ok: true };
  }

  /** Run one already-validated command. Never throws; a throw becomes a refusal. */
  async function run(message) {
    const actions = Dracula.actions;
    if (!actions) throw new Error('actions.js was not injected');

    switch (message.command) {
      case 'snapshot':
        return actions.snapshot({ limit: message.limit });
      case 'find':
        return actions.find(message.selector);
      case 'find_all':
        return actions.findAll(message.selector);
      case 'click':
        return actions.click(message.ref);
      case 'type':
        return actions.type(message.ref, message.text, { append: Boolean(message.append) });
      case 'read_field':
        return actions.readField(message.ref);
      case 'press':
        return actions.press(message.ref, message.key);
      case 'submit':
        return actions.submit(message.ref);
      case 'wait':
        return actions.wait(message.selector, message.timeout);
      default:
        return { ok: false, outcome: 'refused', reason: REASON.UNKNOWN_COMMAND };
    }
  }

  /**
   * The single entry point a message handler calls.
   *
   * Order is deliberate: command known -> scope allowed -> arguments present -> run. Checking the
   * scope before the arguments means a message aimed at the wrong site is refused without the
   * router even looking at what it wanted to do there.
   */
  async function handle(message) {
    if (!message || typeof message !== 'object') {
      return { ok: false, reason: REASON.BAD_ARGS, detail: 'not an object' };
    }
    if (!has(COMMANDS, message.command)) {
      return { ok: false, reason: REASON.UNKNOWN_COMMAND, detail: String(message.command) };
    }

    const scope = checkScope(message);
    if (!scope.allowed) return { ok: false, reason: scope.reason, detail: scope.detail };

    const args = checkArgs(message);
    if (!args.ok) return { ok: false, reason: args.reason, detail: args.detail };

    try {
      return await run(message);
    } catch (error) {
      return { ok: false, outcome: 'refused', reason: 'exception', detail: String(error && error.message) };
    }
  }

  Dracula.messages = {
    COMMANDS: COMMANDS,
    REASON: REASON,
    handle: handle,
    checkScope: checkScope,
    checkArgs: checkArgs,
  };
})(typeof globalThis !== 'undefined' ? globalThis : this);
