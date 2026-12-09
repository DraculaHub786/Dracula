// path: extension/pairing.js
// T5.4: read the nonce from the loopback pairing page and send it to the service worker.
//
// This script is injected only into a page whose URL the worker has already checked is the core's
// loopback `/pair/<nonce>` URL. It reads a marker element and sends one `dracula-pair` message.
// It sends nothing on any other page, and it has no network access of its own.
//
// **The nonce is a capability, not an identity.** This page cannot say which Chrome profile it is
// in, and the core does not trust it to: it matches the nonce against the profile it opened the
// page in. A page that changes the nonce only gets a refusal.

/* global chrome, document, location */

function readPairingNonce() {
  const marker = document.getElementById('dracula-pairing-nonce');
  return marker ? String(marker.getAttribute('data-nonce') || '').trim() : '';
}

function sendPairingNonce() {
  const nonce = readPairingNonce();
  if (!nonce) return false;
  const loopback = 'http://127.0.0.1:47821/pair/';
  const local = 'http://localhost:47821/pair/';
  if (!location.href.startsWith(loopback) && !location.href.startsWith(local)) return false;
  if (!chrome.runtime || !chrome.runtime.sendMessage) return false;
  chrome.runtime.sendMessage({ type: 'dracula-pair', nonce });
  return true;
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', sendPairingNonce);
} else {
  sendPairingNonce();
}
