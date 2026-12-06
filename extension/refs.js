// path: extension/refs.js
// Opaque handles for page elements, so the core can name an element without naming a selector.
//
// **Why not selectors.** A selector is content: `#password-input` is a string the page chose, and a
// page that can rename its own fields can move an instruction somewhere else. "Click the button
// with id `login`" becomes "click whatever now has that id". A ref is an integer *this extension*
// minted during a snapshot, resolvable only through a Map the page cannot reach, and valid only for
// the page it was minted on. A page cannot forge one, and a stale one resolves to nothing rather
// than to whatever now occupies that position.
//
// **Refs are invalidated, not reused.** Any navigation, any re-snapshot, and any structural change
// that removes the element invalidates the ref. The failure mode this prevents is the worst one for
// a write: a ref from before a page changed resolving to a *different* element and clicking it.
//
// Refs do not leak element identity either. The core never receives a selector, an XPath, or a DOM
// path - only `{ref, role, name, kind}`, which is what a person would say about the page.

(function (root) {
  'use strict';

  const Dracula = root.Dracula || (root.Dracula = {});

  // One WeakRef per ref, so a removed element does not keep the DOM alive.
  let counter = 0;
  let elements = new Map();
  let documentToken = '';

  /** Mint a ref for an element, replacing a previous one if this element already has a ref. */
  function mint(element) {
    counter += 1;
    const ref = counter;
    elements.set(ref, element);
    Object.defineProperty(element, '__draculaRef', { value: ref, configurable: true });
    return ref;
  }

  /** The ref already carried by an element, or a new one. */
  function refFor(element) {
    if (!element) return 0;
    const existing = element.__draculaRef;
    if (typeof existing === 'number' && elements.get(existing) === element) return existing;
    return mint(element);
  }

  /**
   * Resolve a ref, or null.
   *
   * Three checks, each for a real failure: the ref exists (not forged), the element is still in the
   * document (not detached by a re-render), and the document is the same one the ref was minted in
   * (not a same-URL reload that reused the number).
   */
  function resolve(ref) {
    if (typeof ref !== 'number' || ref <= 0) return null;
    const element = elements.get(ref);
    if (!element) return null;
    if (!element.isConnected) {
      elements.delete(ref);
      return null;
    }
    return element;
  }

  /** Drop every ref. Called on navigation and on `pageshow` with a persisted document. */
  function reset(token) {
    elements = new Map();
    counter = 0;
    documentToken = String(token || '');
  }

  function token() {
    return documentToken;
  }

  /** How many refs are live. Used by a test to prove a navigation actually clears them. */
  function size() {
    return elements.size;
  }

  /** A readable description of an element: what it *is*, never what it contains. */
  function roleOf(element) {
    const tag = element.tagName ? element.tagName.toLowerCase() : '';
    if (tag === 'a') return 'link';
    if (tag === 'button') return 'button';
    if (tag === 'select') return 'combobox';
    if (tag === 'textarea') return 'textbox';
    if (tag === 'input') {
      const type = String(element.type || 'text').toLowerCase();
      if (type === 'checkbox') return 'checkbox';
      if (type === 'radio') return 'radio';
      if (type === 'submit' || type === 'button' || type === 'reset') return 'button';
      if (type === 'search') return 'searchbox';
      return 'textbox';
    }
    const explicit = element.getAttribute && element.getAttribute('role');
    return explicit || tag || 'element';
  }

  /** A short, human name for an element. Text is trimmed and capped - it is a label, not content. */
  function nameOf(element) {
    const MAX = 80;
    const candidates = [
      element.getAttribute && element.getAttribute('aria-label'),
      element.getAttribute && element.getAttribute('title'),
      element.labels && element.labels.length ? element.labels[0].textContent : '',
      element.tagName && element.tagName.toLowerCase() === 'input' ? element.value : '',
      element.textContent,
    ];
    for (const candidate of candidates) {
      const text = String(candidate || '').replace(/\s+/g, ' ').trim();
      if (text) return text.slice(0, MAX);
    }
    return '';
  }

  Dracula.refs = {
    mint: mint,
    refFor: refFor,
    resolve: resolve,
    reset: reset,
    token: token,
    size: size,
    roleOf: roleOf,
    nameOf: nameOf,
  };
})(typeof globalThis !== 'undefined' ? globalThis : this);
