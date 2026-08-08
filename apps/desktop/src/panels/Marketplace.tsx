import { useEffect, useState } from 'react';

import './Marketplace.css';

interface Grant {
  capability: string;
  level: number;
  levelLabel: string;
  reason: string;
  scope: string[];
}

interface Listing {
  id: string;
  name: string;
  version: string;
  author: string;
  category: string;
  description: string;
  role: string;
  skills: string[];
  permissions: Grant[];
  installed: boolean;
  source: string;
}

interface Installed {
  id: string;
  name: string;
  version: string;
  category: string;
  description: string;
  enabled: boolean;
  granted: string[];
  withheld: string[];
}

type Tab = 'browse' | 'installed';

const LEVEL_CLASS = ['lvl0', 'lvl1', 'lvl2', 'lvl3', 'lvl4'];

export function Marketplace({ onClose }: { onClose: () => void }) {
  const [tab, setTab] = useState<Tab>('browse');
  const [listings, setListings] = useState<Listing[] | null>(null);
  const [installed, setInstalled] = useState<Installed[] | null>(null);
  const [categories, setCategories] = useState<string[]>([]);
  const [category, setCategory] = useState('');
  const [term, setTerm] = useState('');
  const [error, setError] = useState('');
  const [reviewing, setReviewing] = useState<Listing | null>(null);
  const [busy, setBusy] = useState('');

  const load = async () => {
    try {
      const [store, mine] = await Promise.all([
        fetch('/api/store/available').then((r) => r.json()),
        fetch('/api/workers?all=true').then((r) => r.json()),
      ]);
      setListings(store.workers ?? []);
      setCategories(store.categories ?? []);
      setInstalled(mine.workers ?? []);
      setError('');
    } catch {
      setError('Could not reach Core. Start it with: helios up');
    }
  };

  useEffect(() => {
    void load();
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      // Escape backs out of the review first, then closes. Closing the whole panel
      // from a half-made decision loses the user's place.
      reviewing ? setReviewing(null) : onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose, reviewing]);

  const install = async (listing: Listing, approved: string[]) => {
    setBusy(listing.id);
    try {
      const prepared = await fetch('/api/workers/prepare', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ source: listing.source }),
      });
      if (!prepared.ok) throw new Error((await prepared.json()).detail ?? 'could not prepare');

      const done = await fetch(`/api/workers/${listing.id}/install`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ approved }),
      });
      if (!done.ok) throw new Error((await done.json()).detail ?? 'could not install');

      setReviewing(null);
      await load();
      setTab('installed');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Install failed');
    } finally {
      setBusy('');
    }
  };

  const remove = async (id: string) => {
    setBusy(id);
    try {
      await fetch(`/api/workers/${id}`, { method: 'DELETE' });
      await load();
    } finally {
      setBusy('');
    }
  };

  const toggle = async (worker: Installed) => {
    setBusy(worker.id);
    try {
      await fetch(`/api/workers/${worker.id}/enabled?enabled=${!worker.enabled}`, {
        method: 'POST',
      });
      await load();
    } finally {
      setBusy('');
    }
  };

  const matches = (text: string) => !term || text.toLowerCase().includes(term.toLowerCase());
  const browse = (listings ?? []).filter(
    (l) =>
      (!category || l.category === category) &&
      matches(`${l.name} ${l.id} ${l.description} ${l.skills.join(' ')}`),
  );
  const mine = (installed ?? []).filter((w) => matches(`${w.name} ${w.id} ${w.description}`));

  return (
    <div className="market-scrim" role="dialog" aria-modal="true" aria-label="Worker marketplace">
      <div className="market">
        <header className="market-head">
          <div>
            <h2 className="display">Workers</h2>
            <p className="market-stand">
              Hiring a worker grants it access to this machine. Read what it asks for
              before you read anything else.
            </p>
          </div>
          <button className="market-close" onClick={onClose} aria-label="Close">
            ✕
          </button>
        </header>

        <div className="market-tabs">
          <button
            className={`market-tab ${tab === 'browse' ? 'is-on' : ''}`}
            onClick={() => setTab('browse')}
          >
            Available <span className="mono">{listings?.length ?? '—'}</span>
          </button>
          <button
            className={`market-tab ${tab === 'installed' ? 'is-on' : ''}`}
            onClick={() => setTab('installed')}
          >
            Installed <span className="mono">{installed?.length ?? '—'}</span>
          </button>
        </div>

        <div className="market-filters">
          <input
            className="market-search"
            placeholder="Search by role, skill or what it does"
            value={term}
            onChange={(e) => setTerm(e.target.value)}
            aria-label="Search workers"
          />
          {tab === 'browse' && categories.length > 1 ? (
            <div className="market-cats">
              <button
                className={`market-cat ${category === '' ? 'is-on' : ''}`}
                onClick={() => setCategory('')}
              >
                all
              </button>
              {categories.map((c) => (
                <button
                  key={c}
                  className={`market-cat ${category === c ? 'is-on' : ''}`}
                  onClick={() => setCategory(c)}
                >
                  {c}
                </button>
              ))}
            </div>
          ) : null}
        </div>

        {error ? <p className="market-error">{error}</p> : null}

        <div className="market-body">
          {tab === 'browse' ? (
            listings === null ? (
              <p className="market-empty">Reading the shelf…</p>
            ) : browse.length === 0 ? (
              <p className="market-empty">
                Nothing here.
                <br />
                <span className="mono">helios worker new my.worker</span>
              </p>
            ) : (
              <ul className="market-list">
                {browse.map((listing) => (
                  <li className="market-row" key={listing.id}>
                    <div className="market-who">
                      {listing.role ? <div className="market-role mono">{listing.role}</div> : null}
                      <div className="market-name display">
                        {listing.name}
                        <span className="market-ver mono">{listing.version}</span>
                      </div>
                      <div className="market-id mono">
                        {listing.id} · {listing.author}
                      </div>
                      <p className="market-desc">{listing.description}</p>
                      <div className="market-ledger">
                        {listing.permissions.length === 0 ? (
                          <span className="grant is-none">asks for nothing</span>
                        ) : (
                          listing.permissions.map((p) => (
                            <span
                              className={`grant ${LEVEL_CLASS[p.level] ?? 'lvl2'}`}
                              key={p.capability}
                              title={p.reason}
                            >
                              {p.capability}
                            </span>
                          ))
                        )}
                      </div>
                    </div>
                    <button
                      className="market-toggle"
                      disabled={listing.installed || busy === listing.id}
                      onClick={() => setReviewing(listing)}
                    >
                      {listing.installed ? 'Installed' : 'Review'}
                    </button>
                  </li>
                ))}
              </ul>
            )
          ) : installed === null ? (
            <p className="market-empty">Reading installed workers…</p>
          ) : mine.length === 0 ? (
            <p className="market-empty">Nothing installed yet. Try the Available tab.</p>
          ) : (
            <ul className="market-list">
              {mine.map((worker) => (
                <li className={`market-row ${worker.enabled ? '' : 'is-off'}`} key={worker.id}>
                  <div className="market-who">
                    <div className="market-name display">
                      {worker.name}
                      <span className="market-ver mono">{worker.version}</span>
                      {!worker.enabled ? <span className="market-off mono">disabled</span> : null}
                    </div>
                    <div className="market-id mono">{worker.id}</div>
                    <p className="market-desc">{worker.description}</p>
                    <div className="market-ledger">
                      {worker.granted.map((c) => (
                        <span className="grant lvl1" key={c}>
                          {c}
                        </span>
                      ))}
                      {worker.withheld.map((c) => (
                        <span className="grant is-withheld" key={c} title="Asked for, not granted">
                          {c}
                        </span>
                      ))}
                    </div>
                  </div>
                  <div className="market-actions">
                    <button
                      className="market-toggle"
                      onClick={() => void toggle(worker)}
                      disabled={busy === worker.id}
                    >
                      {worker.enabled ? 'Disable' : 'Enable'}
                    </button>
                    <button
                      className="market-remove"
                      onClick={() => void remove(worker.id)}
                      disabled={busy === worker.id}
                    >
                      Uninstall
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>

        <footer className="market-foot mono">
          Build your own: <b>helios worker new my.worker</b>
        </footer>
      </div>

      {reviewing ? (
        <Review
          listing={reviewing}
          busy={busy === reviewing.id}
          onCancel={() => setReviewing(null)}
          onConfirm={(approved) => void install(reviewing, approved)}
        />
      ) : null}
    </div>
  );
}

/** The decision. Every capability is opt-out, and the reason is always visible —
 *  a list of capability names with no reasons is what teaches people to click Allow. */
function Review({
  listing,
  busy,
  onCancel,
  onConfirm,
}: {
  listing: Listing;
  busy: boolean;
  onCancel: () => void;
  onConfirm: (approved: string[]) => void;
}) {
  const [approved, setApproved] = useState<string[]>(
    listing.permissions.map((p) => p.capability),
  );

  const flip = (capability: string) =>
    setApproved((current) =>
      current.includes(capability)
        ? current.filter((c) => c !== capability)
        : [...current, capability],
    );

  return (
    <div className="review-scrim" role="dialog" aria-modal="true" aria-label="Review permissions">
      <div className="review">
        <h3 className="display">
          {listing.name} <span className="mono">{listing.version}</span>
        </h3>
        <p className="review-stand">{listing.description}</p>

        {listing.permissions.length === 0 ? (
          <p className="review-none">
            This worker asks for nothing. It can only use what you tell it in conversation.
          </p>
        ) : (
          <>
            <div className="review-head mono">It is asking to</div>
            <ul className="review-list">
              {listing.permissions.map((p) => (
                <li className="review-item" key={p.capability}>
                  <label>
                    <input
                      type="checkbox"
                      checked={approved.includes(p.capability)}
                      onChange={() => flip(p.capability)}
                    />
                    <span>
                      <span className={`grant ${LEVEL_CLASS[p.level] ?? 'lvl2'}`}>
                        {p.levelLabel}
                      </span>
                      <span className="review-cap mono">{p.capability}</span>
                      <span className="review-why">{p.reason}</span>
                      {p.scope.length ? (
                        <span className="review-scope mono">only {p.scope.join(', ')}</span>
                      ) : null}
                    </span>
                  </label>
                </li>
              ))}
            </ul>
            {approved.length < listing.permissions.length ? (
              <p className="review-partial">
                It will run without the unticked ones. Expect it to say what it could not do.
              </p>
            ) : null}
          </>
        )}

        <div className="review-actions">
          <button className="review-cancel" onClick={onCancel} disabled={busy}>
            Cancel
          </button>
          <button className="review-go" onClick={() => onConfirm(approved)} disabled={busy}>
            {busy ? 'Installing…' : `Install and grant ${approved.length}`}
          </button>
        </div>
      </div>
    </div>
  );
}
