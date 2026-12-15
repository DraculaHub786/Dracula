import { useEffect, useState, type ReactNode } from 'react';
import { Check, ChevronRight, ExternalLink } from 'lucide-react';

import type { BrowserOnboarding } from './protocol';
import { send } from './socket';
import { useHud } from './store';

const EXTENSION_ID = 'eofgcfgmejamhjocbnmcohokngkdmkol';

type Profile = BrowserOnboarding['profiles'][number];

function Status({ ok, children }: { ok: boolean; children: ReactNode }) {
  return (
    <span className={`ob-browser__status${ok ? ' is-ok' : ''}`}>
      {ok && <Check size={14} />}
      {children}
    </span>
  );
}

function Install({ browser }: { browser?: BrowserOnboarding }) {
  const registered = Boolean(browser?.host.registered && browser.host.present);
  return (
    <section className="ob-browser__section">
      <h3 className="ob-section-label">1. Install the extension</h3>
      <ol className="ob-browser__steps">
        <li>Open <code>chrome://extensions</code> in Chrome.</li>
        <li>
          Turn on <strong>Developer mode</strong>, choose <strong>Load unpacked</strong>, and select
          the <code>extension/</code> folder in this repository.
        </li>
        <li>Check the extension ID is <code>{EXTENSION_ID}</code>.</li>
        <li>
          Register Chrome's native-messaging host.{' '}
          <Status ok={registered}>{registered ? 'Registered' : 'Not registered'}</Status>
        </li>
      </ol>
      {!registered && (
        <pre className="ob-browser__command">
          uv run python -m dracula.dracula.browser.register register
        </pre>
      )}
    </section>
  );
}

function Pair({ browser }: { browser?: BrowserOnboarding }) {
  const [profile, setProfile] = useState('');
  const profiles = browser?.profiles ?? [];
  const paired = browser?.paired.profiles ?? [];

  useEffect(() => {
    if (!profile && profiles.length) setProfile(profiles[0].directory);
  }, [profile, profiles]);

  return (
    <section className="ob-browser__section">
      <h3 className="ob-section-label">2. Pair a Chrome profile</h3>
      <p className="ob-step-desc">
        Dracula opens a one-time pairing page in the profile you choose. In that tab, click the
        Dracula toolbar icon to grant access to the page; the extension sends the nonce back and
        pairing completes automatically.
      </p>
      {profiles.length ? (
        <div className="ob-browser__row">
          <select
            aria-label="Chrome profile"
            value={profile}
            onChange={(e) => setProfile(e.target.value)}
          >
            {profiles.map((p: Profile) => (
              <option key={p.directory} value={p.directory}>{p.label}</option>
            ))}
          </select>
          <button
            className="btn btn--primary"
            onClick={() => send({ type: 'browser.onboarding', action: 'pair', profile })}
            disabled={!profile}
          >
            Open pairing page
          </button>
        </div>
      ) : (
        <p className="ob-hint">No Chrome profiles were found on this machine.</p>
      )}
      {paired.length > 0 && (
        <p className="ob-browser__result">
          <Check size={14} /> Paired: {paired.map((p) => p.directory).join(', ')}
        </p>
      )}
    </section>
  );
}

function Verify({ browser }: { browser?: BrowserOnboarding }) {
  const connected = browser?.extension.state === 'connected';
  return (
    <section className="ob-browser__section">
      <h3 className="ob-section-label">3. Verify the connection</h3>
      <p className="ob-step-desc">
        This sends a real ping through the native host to the extension. It only says connected
        when the extension answers.
      </p>
      <button
        className="btn"
        onClick={() => send({ type: 'browser.onboarding', action: 'verify' })}
      >
        Verify connection
      </button>
      <Status ok={connected}>
        {connected
          ? `Connected${browser?.extension.version ? ` · v${browser.extension.version}` : ''}`
          : 'Not verified'}
      </Status>
    </section>
  );
}

function SitePermission({ browser }: { browser?: BrowserOnboarding }) {
  const [site, setSite] = useState('');
  const [profile, setProfile] = useState('');
  const profiles = browser?.profiles ?? [];

  useEffect(() => {
    if (!profile && profiles.length) setProfile(profiles[0].directory);
  }, [profile, profiles]);

  return (
    <section className="ob-browser__section">
      <h3 className="ob-section-label">4. Allow one site</h3>
      <p className="ob-step-desc">
        Chrome grants site access only after a click on the extension's toolbar icon. Dracula opens
        the page; click the icon in that tab and allow the site. There is no all-sites permission.
      </p>
      <div className="ob-browser__row">
        <select
          aria-label="Profile for site permission"
          value={profile}
          onChange={(e) => setProfile(e.target.value)}
        >
          {profiles.map((p: Profile) => (
            <option key={p.directory} value={p.directory}>{p.label}</option>
          ))}
        </select>
        <input
          type="url"
          value={site}
          onChange={(e) => setSite(e.target.value)}
          aria-label="Site to allow"
          placeholder="https://example.com"
        />
        <button
          className="btn"
          onClick={() => send({
            type: 'browser.onboarding', action: 'site_permission', url: site.trim(), profile,
          })}
          disabled={!site.trim() || !profile}
        >
          <ExternalLink size={14} /> Open site
        </button>
      </div>
    </section>
  );
}

function ActionFeedback() {
  const result = useHud((s) => s.browserResult);
  if (!result) return null;

  let text = '';
  if (result.ok && result.action === 'pair') {
    text = `Pairing page opened in ${result.label ?? result.profile}. Click the Dracula toolbar icon in that tab to finish.`;
  } else if (result.ok && result.action === 'verify') {
    text = 'The extension answered the ping. The whole path is connected.';
  } else if (result.ok && result.action === 'site_permission') {
    text = `Opened ${result.url ?? 'the site'}. Click the Dracula toolbar icon in that tab to grant access.`;
  } else {
    text = result.detail ?? result.reason ?? 'That did not work.';
  }

  return (
    <p className={`ob-browser__feedback${result.ok ? ' is-ok' : ' is-error'}`} role="status">
      {text}
    </p>
  );
}

export function BrowserStep({ onNext }: { onNext: () => void }) {
  const browser = useHud((s) => s.integrations?.browser);
  return (
    <div className="ob-step ob-step--slide ob-browser">
      <h2 className="ob-step-title">Connect your Chrome</h2>
      <p className="ob-step-desc">
        Dracula can use the Chrome profile you choose. This is optional, and every site is granted
        separately by you.
      </p>
      <Install browser={browser} />
      <Pair browser={browser} />
      <Verify browser={browser} />
      <SitePermission browser={browser} />
      <ActionFeedback />
      <div className="ob-actions">
        <button className="ob-cta" onClick={onNext}>
          Continue <ChevronRight size={18} />
        </button>
        <button className="ob-skip" onClick={onNext}>Skip for now</button>
      </div>
    </div>
  );
}

