// path: extension/scope.js
// What a command is allowed to touch, decided from the contract scope it carries (T5.3).
//
// **Default deny, and the default is the whole design.** A command without a scope, or with an
// empty one, is refused - not treated as "unscoped, so allow". This matters because the failure
// mode of an allow-list is a command that arrives without the field that would have constrained
// it: a missing key, a typo, a worker restarted mid-request. Every one of those is a refusal here,
// whereas a deny-list would treat each of them as permission.
//
// **The scope is data the core sends, and it is not trusted.** This module is the thing that
// decides, so it re-derives the answer from the tab's real URL rather than from anything the page
// says about itself. `scope.domains` is a list of hosts the core believes it may act on; the
// actual URL is checked against it here.
//
// **Effects are separate from domains.** Reaching a page is not permission to submit on it. The
// plan separates reads (`snapshot`, `read_field`) from writes (`click`, `type`, `press`) from the
// two that leave the machine (`navigate`, `submit`), and a scope that allows the first must not
// silently allow the third.

(function (root) {
  'use strict';

  const Dracula = root.Dracula || (root.Dracula = {});

  // Ordered least to most consequential. A scope lists the effects it permits; anything not listed
  // is refused. Kept here rather than in the core so the extension cannot be argued into an effect
  // it does not have a name for.
  const EFFECTS = Object.freeze({
    SNAPSHOT: 'snapshot',
    READ_FIELD: 'read_field',
    FIND: 'find',
    CLICK: 'click',
    TYPE: 'type',
    PRESS: 'press',
    NAVIGATE: 'navigate',
    SUBMIT: 'submit',
  });

  const READ_EFFECTS = Object.freeze([EFFECTS.SNAPSHOT, EFFECTS.READ_FIELD, EFFECTS.FIND]);

  /** Refusal reasons, as values. Every call site reports one, so a test can assert *why*. */
  const REASON = Object.freeze({
    NO_SCOPE: 'no_scope',
    BAD_URL: 'bad_url',
    DOMAIN: 'domain_not_allowed',
    EFFECT: 'effect_not_allowed',
    REDIRECT: 'redirect_not_allowed',
  });

  function refuse(reason, detail) {
    return { allowed: false, reason: reason, detail: detail || '' };
  }

  function allow() {
    return { allowed: true, reason: '', detail: '' };
  }

  /** Parse a URL, returning null rather than throwing so a malformed value is a refusal. */
  function parse(url) {
    try {
      return new URL(String(url));
    } catch {
      return null;
    }
  }

  /**
   * Whether `host` is named by `pattern`.
   *
   * A pattern of `example.com` matches `example.com` and `www.example.com` - the plan's site packs
   * are written per site, and requiring the core to enumerate every subdomain would make a pack
   * wrong the first time a site adds `m.`. A leading `*.` is accepted and means the same thing.
   * There is no wildcard in the other direction: `www.example.com` does not match `example.com`,
   * because a scope for one host is not a scope for its parent.
   *
   * **Suffix confusion is the failure this guards.** `example.com.evil.test` ends with
   * `example.com` as a *string* but is not a subdomain. Comparing on the label boundary rather than
   * with `endsWith` is the whole point; the `(^|\\.)` anchor is load-bearing.
   */
  function hostMatches(host, pattern) {
    const clean = String(pattern || '').toLowerCase().replace(/^\*\./, '').trim();
    if (!clean) return false;
    const target = String(host || '').toLowerCase();
    if (!target) return false;
    if (target === clean) return true;
    return target.endsWith('.' + clean);
  }

  /** Whether the scheme is one this extension acts on at all. */
  function schemeAllowed(url) {
    return url.protocol === 'https:' || url.protocol === 'http:';
  }

  /**
   * Check a command against its scope. Returns `{allowed, reason, detail}` - never throws, because
   * a throw inside a content script is a silent message failure the core would have to time out on.
   */
  function check(scope, effect, url) {
    if (!scope || typeof scope !== 'object') return refuse(REASON.NO_SCOPE, 'missing');
    const domains = Array.isArray(scope.domains) ? scope.domains : [];
    const effects = Array.isArray(scope.effects) ? scope.effects : [];
    if (domains.length === 0) return refuse(REASON.NO_SCOPE, 'no domains');
    if (effects.length === 0) return refuse(REASON.NO_SCOPE, 'no effects');

    const parsed = parse(url);
    if (!parsed) return refuse(REASON.BAD_URL, String(url || ''));
    if (!schemeAllowed(parsed)) return refuse(REASON.DOMAIN, parsed.protocol);

    const inDomain = domains.some((pattern) => hostMatches(parsed.hostname, pattern));
    const authDomains = Array.isArray(scope.authDomains) ? scope.authDomains : [];
    const inLoginDomain = String(scope.step || '') === 'login'
      && authDomains.some((pattern) => hostMatches(parsed.hostname, pattern));
    if (!inDomain && !inLoginDomain) return refuse(REASON.DOMAIN, parsed.hostname);

    if (!effects.includes(effect)) return refuse(REASON.EFFECT, String(effect || ''));
    return allow();
  }

  /**
   * Whether a navigation may proceed during a login handoff (T5.3).
   *
   * Two conditions, both required. The target must be a domain the scope names, **and** the flow
   * must be a login step - because the plan allows a redirect through an auth domain, not a free
   * jump to any site the scope happens to mention. A `step` that is not `login` may only navigate
   * within the current document's own origin, which `check` above has already constrained.
   */
  function checkRedirect(scope, target, step) {
    if (!scope || typeof scope !== 'object') return refuse(REASON.NO_SCOPE, 'missing');
    if (String(step || '') !== 'login') return refuse(REASON.REDIRECT, 'not a login step');

    const authDomains = Array.isArray(scope.authDomains) ? scope.authDomains : [];
    if (authDomains.length === 0) return refuse(REASON.REDIRECT, 'no auth domains');

    const parsed = parse(target);
    if (!parsed) return refuse(REASON.BAD_URL, String(target || ''));
    if (!schemeAllowed(parsed)) return refuse(REASON.DOMAIN, parsed.protocol);

    if (!authDomains.some((pattern) => hostMatches(parsed.hostname, pattern))) {
      return refuse(REASON.REDIRECT, parsed.hostname);
    }
    return allow();
  }

  /** Whether an effect mutates the page. Used to decide if a click needs confirming. */
  function isWrite(effect) {
    return !READ_EFFECTS.includes(effect);
  }

  Dracula.scope = {
    EFFECTS: EFFECTS,
    READ_EFFECTS: READ_EFFECTS,
    REASON: REASON,
    check: check,
    checkRedirect: checkRedirect,
    hostMatches: hostMatches,
    isWrite: isWrite,
  };
})(typeof globalThis !== 'undefined' ? globalThis : this);
