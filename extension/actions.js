// path: extension/actions.js
// The six things the core may ask a page to do: snapshot, click, type, read_field, press, wait.
//
// **Every action takes the guard first.** `type` and `read_field` consult `fieldGuard` before they
// look at an element's value, and the refusal happens *before* the value is read, not after. That
// ordering is the whole of T5.1's "done when": there is no code path in which a password's value
// exists in a variable that could be returned.
//
// **Typing has to satisfy three different worlds.** A plain `<input>` takes `.value`. A React
// controlled input tracks its own last value on the DOM node and ignores a plain `.value` assignment
// at re-render time, so the value is set through the *prototype* setter and then announced with
// `input` + `change`. A contenteditable expects `insertText` through the editing command so undo and
// the caret behave. Doing only the first leaves a field that looks filled and submits empty - the
// most common way a browser automation silently fails.
//
// **`wait` waits for something, or it is not a wait.** It resolves when the selector matches, or
// rejects at the deadline. A wait that returns immediately regardless is worse than none: it makes
// the caller believe a page settled.

(function (root) {
  'use strict';

  const Dracula = root.Dracula || (root.Dracula = {});

  const OUTCOME = Object.freeze({
    OK: 'ok',
    REFUSED: 'refused',
    STALE_REF: 'stale_ref',
    NOTHING: 'nothing',
    TIMEOUT: 'timeout',
  });

  /** Elements a snapshot will describe. Kept narrow so a huge page does not flood the core. */
  const INTERACTIVE = 'a,button,input,select,textarea,[contenteditable=""],[contenteditable="true"],[role="button"],[role="link"],[role="textbox"],[role="checkbox"]';

  const MAX_NODES = 400;
  const DEFAULT_WAIT_MS = 5000;

  function ok(result) {
    return Object.assign({ ok: true, outcome: OUTCOME.OK }, result || {});
  }

  function refuse(outcome, reason) {
    return { ok: false, outcome: outcome, reason: String(reason || '') };
  }

  function visible(element) {
    if (!element || !element.isConnected) return false;
    const rect = element.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return false;
    const style = root.getComputedStyle ? root.getComputedStyle(element) : null;
    if (style && (style.visibility === 'hidden' || style.display === 'none')) return false;
    return true;
  }

  /**
   * Resolve one strategy from a site pack to a ref, without reading the element's value.
   *
   * The selector kinds are the pack's: role + accessible name, semantic attributes, short
   * structural CSS, or text. This is the only place selectors are resolved; a pack's YAML is data,
   * but the matching lives here so a selector cannot mean different things in different callers.
   */
  function find(strategy) {
    const selector = strategy && typeof strategy === 'object' ? strategy : {};
    const kind = String(selector.kind || '');
    const wanted = String(selector.value == null ? '' : selector.value).trim();
    const wantedName = String(selector.name == null ? '' : selector.name).trim();
    if (!kind || !wanted) return refuse(OUTCOME.NOTHING, 'bad selector');

    const refs = Dracula.refs;
    const all = Array.from(root.document.querySelectorAll('*'));
    const norm = (value) => String(value || '').replace(/\\s+/g, ' ').trim().toLowerCase();
    const target = norm(wanted);
    let candidates = [];

    if (kind === 'role') {
      const targetName = norm(wantedName);
      candidates = all.filter((candidate) => {
        if (norm(refs.roleOf(candidate)) !== target) return false;
        return !targetName || norm(refs.nameOf(candidate)) === targetName;
      });
    } else if (kind === 'label') {
      candidates = all.filter((candidate) => {
        if (!candidate.labels || !candidate.labels.length) return false;
        return norm(Array.from(candidate.labels).map((label) => label.textContent).join(' ')) === target;
      });
    } else if (kind === 'placeholder' || kind === 'name' || kind === 'autocomplete') {
      candidates = all.filter((candidate) => (
        norm(candidate.getAttribute && candidate.getAttribute(kind)) === target
      ));
    } else if (kind === 'css') {
      try {
        candidates = Array.from(root.document.querySelectorAll(wanted));
      } catch {
        return refuse(OUTCOME.NOTHING, 'bad selector');
      }
    } else if (kind === 'text') {
      candidates = all.filter((candidate) => norm(candidate.textContent) === target);
    } else {
      return refuse(OUTCOME.NOTHING, 'unknown selector');
    }

    // Pages often carry a hidden mobile copy and a visible desktop copy of the same control, or a
    // <title> whose text equals a heading. Pick the first *rendered* match, not the first match.
    const element = candidates.find((candidate) => visible(candidate));
    if (!element) return refuse(OUTCOME.NOTHING, kind + ':' + wanted);
    return ok({ ref: refs.refFor(element) });
  }
  /** Resolve every rendered match for a site-pack selector, without reading any field value. */
  function findAll(strategy) {
    const selector = strategy && typeof strategy === 'object' ? strategy : {};
    const kind = String(selector.kind || '');
    const wanted = String(selector.value == null ? '' : selector.value).trim();
    const wantedName = String(selector.name == null ? '' : selector.name).trim();
    if (!kind || !wanted) return refuse(OUTCOME.NOTHING, 'bad selector');

    const refs = Dracula.refs;
    const all = Array.from(root.document.querySelectorAll('*'));
    const norm = (value) => String(value || '').replace(/\s+/g, ' ').trim().toLowerCase();
    const target = norm(wanted);
    let candidates = [];
    if (kind === 'role') {
      const targetName = norm(wantedName);
      candidates = all.filter((candidate) => norm(refs.roleOf(candidate)) === target
        && (!targetName || norm(refs.nameOf(candidate)) === targetName));
    } else if (kind === 'label') {
      candidates = all.filter((candidate) => candidate.labels && candidate.labels.length
        && norm(Array.from(candidate.labels).map((label) => label.textContent).join(' ')) === target);
    } else if (kind === 'placeholder' || kind === 'name' || kind === 'autocomplete') {
      candidates = all.filter((candidate) => norm(candidate.getAttribute && candidate.getAttribute(kind)) === target);
    } else if (kind === 'css') {
      try {
        candidates = Array.from(root.document.querySelectorAll(wanted));
      } catch {
        return refuse(OUTCOME.NOTHING, 'bad selector');
      }
    } else if (kind === 'text') {
      candidates = all.filter((candidate) => norm(candidate.textContent) === target);
    } else {
      return refuse(OUTCOME.NOTHING, 'unknown selector');
    }
    const rendered = candidates.filter((candidate) => visible(candidate));
    if (!rendered.length) return refuse(OUTCOME.NOTHING, kind + ':' + wanted);
    return ok({ elements: rendered.map((element) => ({
      ref: refs.refFor(element), role: refs.roleOf(element), name: refs.nameOf(element),
    })) });
  }



  /**
   * Describe the interactive parts of the page.
   *
   * Forbidden fields are **listed but never valued** - a person reading a snapshot should know a
   * password field is there, because it explains why the login cannot be finished. The description
   * carries `forbidden: true` and no `value` key at all.
   */
  function snapshot(options) {
    const limit = Math.min(Number(options && options.limit) || MAX_NODES, MAX_NODES);
    const guard = Dracula.fieldGuard;
    const refs = Dracula.refs;
    const nodes = [];

    for (const element of root.document.querySelectorAll(INTERACTIVE)) {
      if (nodes.length >= limit) break;
      if (!visible(element)) continue;

      const attributes = guard.attributesOf(element);
      const described = guard.describe(attributes);
      const entry = {
        ref: refs.refFor(element),
        role: refs.roleOf(element),
        name: refs.nameOf(element),
        kind: described.kind,
        forbidden: described.forbidden,
        type: described.type,
        disabled: Boolean(element.disabled),
      };
      // No `value` key for a forbidden field. For an ordinary one it is the current text, which is
      // what makes "did my typing land?" answerable.
      if (!described.forbidden) {
        entry.value = element.isContentEditable ? element.textContent : element.value;
        if (entry.value === undefined) entry.value = '';
        entry.value = String(entry.value).slice(0, 200);
      }
      nodes.push(entry);
    }

    return ok({
      url: String(root.location && root.location.href),
      title: String(root.document && root.document.title),
      nodes: nodes,
      truncated: nodes.length >= limit,
    });
  }

  /** Click an element by ref. Refuses a stale ref rather than clicking whatever is there now. */
  function click(ref) {
    const element = Dracula.refs.resolve(ref);
    if (!element) return refuse(OUTCOME.STALE_REF, String(ref));
    if (element.disabled) return refuse(OUTCOME.NOTHING, 'disabled');
    if (!visible(element)) return refuse(OUTCOME.NOTHING, 'not visible');
    element.scrollIntoView({ block: 'center', inline: 'center' });
    element.click();
    return ok({ ref: ref });
  }

  /** Set a native value so React's own tracker sees the change, then announce it. */
  function setValue(element, value) {
    const proto = Object.getPrototypeOf(element);
    const descriptor = Object.getOwnPropertyDescriptor(proto, 'value');
    if (descriptor && descriptor.set) {
      descriptor.set.call(element, value);
    } else {
      element.value = value;
    }
    element.dispatchEvent(new root.Event('input', { bubbles: true, composed: true }));
    element.dispatchEvent(new root.Event('change', { bubbles: true }));
  }

  /** Type into a field by ref. The guard runs first, so a secret field is refused unread. */
  function type(ref, text, options) {
    const element = Dracula.refs.resolve(ref);
    if (!element) return refuse(OUTCOME.STALE_REF, String(ref));

    const guard = Dracula.fieldGuard;
    const kind = guard.classify(guard.attributesOf(element));
    if (kind) return refuse(OUTCOME.REFUSED, kind);

    if (element.disabled || element.readOnly) return refuse(OUTCOME.NOTHING, 'read only');
    if (!visible(element)) return refuse(OUTCOME.NOTHING, 'not visible');

    element.focus();
    const value = String(text == null ? '' : text);

    if (element.isContentEditable) {
      // `insertText` keeps the caret and the undo stack sane; a textContent assignment does not.
      // When replacing (`!append`), select only this element's contents first so edits overwrite.
      if (!(options && options.append)) {
        const sel = root.getSelection ? root.getSelection() : null;
        if (sel) {
          const range = root.document.createRange();
          range.selectNodeContents(element);
          sel.removeAllRanges();
          sel.addRange(range);
        }
      }
      if (value === '') {
        element.textContent = '';
      } else {
        root.document.execCommand('insertText', false, value);
      }
    } else {
      const replace = options && options.append;
      setValue(element, replace ? String(element.value || '') + value : value);
    }

    element.dispatchEvent(new root.Event('blur', { bubbles: false }));
    return ok({ ref: ref, length: value.length });
  }

  /**
   * Submit through a control the site pack selected. A form containing a secret field is refused:
   * submitting it could authenticate with a credential Dracula is not allowed to handle.
   */
  function submit(ref) {
    const element = Dracula.refs.resolve(ref);
    if (!element) return refuse(OUTCOME.STALE_REF, String(ref));
    if (element.disabled) return refuse(OUTCOME.NOTHING, 'disabled');
    if (!visible(element)) return refuse(OUTCOME.NOTHING, 'not visible');

    const guard = Dracula.fieldGuard;
    const form = element.form || (element.closest && element.closest('form'));
    if (form) {
      const secret = Array.from(form.querySelectorAll('input,textarea,select')).find((field) => (
        guard.classify(guard.attributesOf(field))
      ));
      if (secret) return refuse(OUTCOME.REFUSED, guard.classify(guard.attributesOf(secret)));
    }

    if (element.form && typeof element.form.requestSubmit === 'function') {
      element.form.requestSubmit(element);
    } else {
      element.click();
    }
    return ok({ ref: ref });
  }

  /** Read one field's value - or refuse, by kind, without reading it. */
  function readField(ref) {
    const element = Dracula.refs.resolve(ref);
    if (!element) return refuse(OUTCOME.STALE_REF, String(ref));

    const guard = Dracula.fieldGuard;
    const kind = guard.classify(guard.attributesOf(element));
    if (kind) return refuse(OUTCOME.REFUSED, kind);

    const value = element.isContentEditable ? element.textContent : element.value;
    return ok({ ref: ref, value: String(value == null ? '' : value) });
  }

  /**
   * Press a key on an element. Dispatches the three events a real key press produces, because a
   * handler may listen for any of them and a synthetic `keydown` alone misses Enter-to-submit.
   */
  function press(ref, key) {
    const target = ref ? Dracula.refs.resolve(ref) : root.document.activeElement;
    if (!target) return refuse(OUTCOME.STALE_REF, String(ref));

    const code = String(key || '');
    if (!code) return refuse(OUTCOME.NOTHING, 'no key');

    const init = { key: code, code: code, bubbles: true, cancelable: true, composed: true };
    target.dispatchEvent(new root.KeyboardEvent('keydown', init));
    target.dispatchEvent(new root.KeyboardEvent('keypress', init));
    target.dispatchEvent(new root.KeyboardEvent('keyup', init));
    return ok({ key: code });
  }

  /**
   * Wait until `selector` matches, or reject at the deadline.
   *
   * Rejects on timeout rather than resolving with a flag: a caller that forgets to check the flag
   * would carry on as though the page had settled, which is the failure this exists to prevent.
   */
  function wait(selector, timeoutMs) {
    const budget = Math.max(0, Number(timeoutMs) || DEFAULT_WAIT_MS);
    const needle = String(selector || '');
    if (!needle) return Promise.resolve(refuse(OUTCOME.NOTHING, 'no selector'));
    if (root.document.querySelector(needle)) return Promise.resolve(ok({ selector: needle }));

    return new Promise((resolve) => {
      const deadline = Date.now() + budget;
      const observer = new root.MutationObserver(() => {
        if (root.document.querySelector(needle)) {
          observer.disconnect();
          resolve(ok({ selector: needle }));
        } else if (Date.now() >= deadline) {
          observer.disconnect();
          resolve(refuse(OUTCOME.TIMEOUT, needle));
        }
      });
      observer.observe(root.document.documentElement, { childList: true, subtree: true });
      root.setTimeout(() => {
        observer.disconnect();
        const found = root.document.querySelector(needle);
        resolve(found ? ok({ selector: needle }) : refuse(OUTCOME.TIMEOUT, needle));
      }, budget);
    });
  }

  Dracula.actions = {
    OUTCOME: OUTCOME,
    find: find,
    findAll: findAll,
    snapshot: snapshot,
    click: click,
    type: type,
    readField: readField,
    press: press,
    submit: submit,
    wait: wait,
    visible: visible,
    setValue: setValue,
  };
})(typeof globalThis !== 'undefined' ? globalThis : this);
