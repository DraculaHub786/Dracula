// path: extension/field_guard.js
// The one place that decides what a field *is* (T5.1).
//
// **Why one file and not two.** `src/dracula/tools/browser.py` needs the same judgement before it
// types into a field, and the extension needs it before it types or reads. Two copies of a security
// regex cannot be kept in step: the day one is tightened the other stays loose, and a field Python
// refuses becomes typeable through the extension. So this file is canonical, and the Python side
// *injects this file* rather than keeping a second copy - see `_guard_source()` in browser.py.
//
// **Classic script, not a module.** MV3 content scripts are not modules; `import` would fail at
// injection time. Everything hangs off `globalThis.Dracula` so the files can be injected in order
// into a page, a service worker, or a Node test harness with nothing but `eval`.
//
// The rules, in the order they are applied. Order is load-bearing: a payment field is usually also
// `type=text` with a suggestive name, and a one-time-code field is usually a plain text input. The
// specific reason wins over the generic one so the person is told the truth.
//
//   password  type=password, or a name/autocomplete/id that says so
//   secret    OTP, 2FA, verification code, passcode, SSN, passport
//   payment   card number, CVV/CVC, IBAN, routing, account number
//
// A field of any of those kinds is **never read and never typed**. Not "read then redacted": the
// value is never fetched, so a later change cannot leak something that was never loaded.

(function (root) {
  'use strict';

  const Dracula = root.Dracula || (root.Dracula = {});

  const PASSWORD = 'password';
  const SECRET = 'secret';
  const PAYMENT = 'payment';

  // Each pattern is named, so a refusal can say *why* rather than just "no".
  const SECRET_PATTERN =
    /one.?time|otp|verification.?code|2fa|passcode|\bssn\b|social.?security|passport/;
  const PAYMENT_PATTERN =
    /\bcc-|card.?number|cardnumber|cvv|cvc|security.?code|iban|routing|account.?number/;
  // The boundary shape is deliberate. `\b` does not fire between `_` and a letter, so a plain
  // `\bpassword\b` would miss `user_passwd`; and putting `passw` before `password` would let the
  // shorter alternative match and then fail the trailing boundary. Both were measured bugs.
  const PASSWORD_PATTERN = /(^|[^a-z])(passphrase|password|passwd|passw|pwd)([^a-z]|$)/;

  /**
   * Classify a field from its own attributes.
   *
   * Takes plain values rather than an element so it can be called from a content script, from the
   * Python side through Playwright, and from a Node harness with no DOM at all. `type` is the DOM's
   * lowercased `element.type`, which is `'password'` for `<input type=password>` and `'text'` for an
   * `<input>` with no type at all - that last detail is the reason the name check exists.
   */
  function classify(field) {
    if (!field) return '';
    const type = String(field.type || '').toLowerCase();
    const blob = [type, field.name, field.id, field.autocomplete, field.ariaLabel,
      field.placeholder, field.label].filter(Boolean).join(' ').toLowerCase();

    if (type === 'password') return PASSWORD;
    if (SECRET_PATTERN.test(blob)) return SECRET;
    if (PAYMENT_PATTERN.test(blob)) return PAYMENT;
    if (PASSWORD_PATTERN.test(blob)) return PASSWORD;
    return '';
  }

  /** Whether a field may be read or typed into at all. The single gate every command goes through. */
  function isForbidden(field) {
    return classify(field) !== '';
  }

  /**
   * What may be said about a field over the wire.
   *
   * **No `value` key, ever** - not empty, not hashed, absent. A snapshot is what the model sees, so
   * a field is described only by what it *is*. Building the object without the key means there is
   * no moment at which it exists and could be logged.
   */
  function describe(field) {
    const kind = classify(field);
    return {
      kind: kind,
      forbidden: kind !== '',
      type: (field && field.type) || 'text',
      name: (field && field.name) || '',
      id: (field && field.id) || '',
      ariaLabel: (field && field.ariaLabel) || '',
      placeholder: (field && field.placeholder) || '',
    };
  }

  /** The attribute object `classify` wants, read from a real element. */
  function attributesOf(element) {
    const label = element.labels && element.labels.length ? element.labels[0].textContent : '';
    return {
      type: element.type || element.getAttribute('type') || '',
      name: element.getAttribute('name') || '',
      id: element.id || '',
      autocomplete: element.getAttribute('autocomplete') || '',
      ariaLabel: element.getAttribute('aria-label') || '',
      placeholder: element.getAttribute('placeholder') || '',
      label: label || '',
    };
  }

  Dracula.fieldGuard = {
    PASSWORD: PASSWORD,
    SECRET: SECRET,
    PAYMENT: PAYMENT,
    classify: classify,
    isForbidden: isForbidden,
    describe: describe,
    attributesOf: attributesOf,
  };
})(typeof globalThis !== 'undefined' ? globalThis : this);
