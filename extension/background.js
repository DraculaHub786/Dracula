// path: extension/background.js
// The service worker: one native port to the host, per-site permission, and tab dispatch.
//
// **The port is the only way out.** This worker never calls `fetch`. It exists so the core can ask
// a page something and nowhere else, which means a page that persuades the extension to run code
// still cannot make it reach the network: there is no code here that does. That is a structural
// property, not a policy - it would take an edit to this file to lose it.
//
// **Permission is checked before the tab is touched, and it is the browser's answer, not ours.**
// `chrome.permissions.contains` asks the thing that actually enforces. A scope check on top of a
// granted permission is defence in depth; a scope check *instead of* one would be a bug that lets
// the content script decide what the user allowed.
//
// **Injection is idempotent.** A tab may already carry the content scripts from an earlier command.
// Injecting twice would define `Dracula.actions` twice, and the second definition would drop every
// ref the first had minted - a stale-ref failure that looks like a page problem. So injection is
// recorded per tab and cleared when the tab navigates.
//
// **Host messages are size-limited.** Chrome caps a native message at 1 MB in each direction and
// kills the port on overflow. A snapshot of a large page can exceed that, so the reply is trimmed
// here rather than discovered as a dropped port by the core.

/* global chrome */

const HOST_NAME = 'com.dracula.host';
const CONTENT_SCRIPTS = ['field_guard.js', 'refs.js', 'scope.js', 'actions.js', 'messages.js'];
const PAIRING_SCRIPT = 'pairing.js';
const MAX_PAYLOAD_BYTES = 900_000; // under Chrome's 1 MB, with room for the envelope

let port = null;
let connectedAt = 0;
const injectedTabs = new Map(); // tabId -> documentId the scripts were injected into

function log(...args) {
  console.debug('[dracula]', ...args);
}

/** Open the native port, or reuse the live one. A port that closed is replaced on next use. */
function connect() {
  if (port) return port;
  port = chrome.runtime.connectNative(HOST_NAME);
  connectedAt = Date.now();

  port.onMessage.addListener((message) => {
    handleHostMessage(message).catch((error) => {
      sendToHost({ type: 'error', detail: String(error && error.message), ref: message && message.id });
    });
  });

  port.onDisconnect.addListener(() => {
    const error = chrome.runtime.lastError;
    log('host disconnected', error && error.message);
    port = null;
  });

  sendToHost({ type: 'hello', version: chrome.runtime.getManifest().version });
  return port;
}

function sendToHost(message) {
  if (!port) return false;
  const text = JSON.stringify(message);
  if (text.length > MAX_PAYLOAD_BYTES) {
    port.postMessage({ type: 'error', detail: 'payload too large', bytes: text.length });
    return false;
  }
  port.postMessage(message);
  return true;
}

/** The origin pattern a permission check needs for a URL, or null if the scheme is not ours. */
function originPatternOf(url) {
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return null;
    return `${parsed.protocol}//${parsed.hostname}/*`;
  } catch {
    return null;
  }
}

async function hasPermission(url) {
  const origin = originPatternOf(url);
  if (!origin) return false;
  return chrome.permissions.contains({ origins: [origin] });
}

/** Whether a tab is the core's loopback pairing page for exactly one nonce.
 *
 * The extension has no general host permission for loopback, and this exact check is what keeps a
 * pairing reader from running on an arbitrary page. A `/pair/` path on any other host or port is
 * just a page.
 */
function isPairingPage(url) {
  try {
    const parsed = new URL(url);
    const portNum = Number(parsed.port || '0');
    return parsed.protocol === 'http:'
      && (parsed.hostname === '127.0.0.1' || parsed.hostname === 'localhost')
      && portNum >= 47821
      && portNum <= 47846
      && /^\/pair\/[A-Za-z0-9_-]{16,}$/.test(parsed.pathname);
  } catch {
    return false;
  }
}

/** Inject the pairing reader after the user has granted loopback site access. */
async function injectPairingReader(tabId) {
  try {
    await chrome.scripting.executeScript({ target: { tabId }, files: [PAIRING_SCRIPT] });
  } catch (error) {
    log('could not read the pairing page', error && error.message);
  }
}

/** Inject the content scripts once per document, and remember which document that was. */
async function ensureInjected(tabId, documentId) {
  const known = injectedTabs.get(tabId);
  if (known && known === documentId) return;
  await chrome.scripting.executeScript({
    target: { tabId, documentIds: [documentId] },
    files: CONTENT_SCRIPTS,
  });
  injectedTabs.set(tabId, documentId);
}

/** Ask the content script to run one command, and wait for its reply. */
async function dispatch(tabId, message) {
  return chrome.tabs.sendMessage(tabId, { type: 'dracula-command', message });
}

/** Handle one message from the host: resolve a tab, check permission, inject, dispatch. */
async function handleHostMessage(message) {
  const id = message && message.id;
  try {
    if (!message || typeof message !== 'object') {
      return sendToHost({ id, ok: false, reason: 'bad_message' });
    }
    if (message.type === 'ping') {
      return sendToHost({ id, ok: true, type: 'pong', uptimeMs: Date.now() - connectedAt });
    }
    if (message.type !== 'command') {
      return sendToHost({ id, ok: false, reason: 'unknown_type' });
    }

    const command = message.command || {};
    const tab = message.tabId
      ? await chrome.tabs.get(message.tabId)
      : (await chrome.tabs.query({ active: true, lastFocusedWindow: true }))[0];

    if (!tab || !tab.id) return sendToHost({ id, ok: false, reason: 'no_tab' });

    // The browser's answer, not ours. A scope check runs again inside the content script.
    if (!(await hasPermission(tab.url))) {
      return sendToHost({ id, ok: false, reason: 'no_permission', origin: originPatternOf(tab.url) });
    }

    await ensureInjected(tab.id, tab.documentId || tab.id);
    const reply = await dispatch(tab.id, command);
    return sendToHost({ id, ok: true, reply });
  } catch (error) {
    return sendToHost({ id, ok: false, reason: 'exception', detail: String(error && error.message) });
  }
}

// The host may connect to us as well, and the core may wake the worker on demand.
chrome.runtime.onConnectNative.addListener((nativePort) => {
  if (nativePort.sender && nativePort.name === HOST_NAME) {
    log('host connected first');
  }
});

chrome.runtime.onInstalled.addListener(() => {
  log('installed', chrome.runtime.getManifest().version);
});

chrome.runtime.onMessage.addListener((message, sender) => {
  // The pairing reader runs in the loopback tab and sends the nonce here. The profile is not
  // here: the core pairs the nonce to the profile it opened this page in.
  if (!message || message.type !== 'dracula-pair') return false;
  if (!sender || !sender.tab || !isPairingPage(sender.tab.url)) {
    log('ignored a pairing nonce from a page that is not the pairing page');
    return false;
  }
  const nonce = String(message.nonce || '');
  if (!/^[A-Za-z0-9_-]{16,}$/.test(nonce)) return false;
  sendToHost({ type: 'pair', nonce });
  return false;
});

chrome.tabs.onUpdated.addListener(async (tabId, changeInfo, tab) => {
  // A navigation invalidates every ref and every injection record for that tab.
  if (changeInfo.status === 'loading') injectedTabs.delete(tabId);
  if (changeInfo.status === 'complete' && tab && isPairingPage(tab.url)) {
    // Loopback is not a standing host permission: it is requested by clicking the action on the
    // pairing page. Once granted, the reader can be injected on future visits too.
    if (await hasPermission(tab.url)) await injectPairingReader(tabId);
  }
});

chrome.tabs.onRemoved.addListener((tabId) => injectedTabs.delete(tabId));

/** Request one site by click, so the grant is attributed to the user and not to a page. */
chrome.action.onClicked.addListener(async (tab) => {
  const origin = tab && originPatternOf(tab.url);
  if (!origin) return;
  const granted = await chrome.permissions.request({ origins: [origin] });
  connect();
  if (granted && tab.id && isPairingPage(tab.url)) await injectPairingReader(tab.id);
});

connect();
