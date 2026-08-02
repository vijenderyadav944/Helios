/**
 * Memory browser.
 *
 * A window onto the vault, not a replacement for it. Every result shows the file it
 * came from, because the point of storing memory as markdown is that you can go and
 * edit the real thing — this screen should make that easier, not hide it.
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import { api } from '../lib/api';
import type { MemoryHit, MemoryStatus } from '../lib/types';
import './MemoryBrowser.css';
import './Modal.css';

export function MemoryBrowser({ onClose }: { onClose: () => void }) {
  const [status, setStatus] = useState<MemoryStatus | null>(null);
  const [query, setQuery] = useState('');
  const [hits, setHits] = useState<MemoryHit[]>([]);
  const [searching, setSearching] = useState(false);
  const [searched, setSearched] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    api.memory().then(setStatus).catch(() => setStatus(null));
    input.current?.focus();
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const search = useCallback(async (text: string) => {
    if (!text.trim()) {
      setHits([]);
      setSearched(false);
      return;
    }
    setSearching(true);
    try {
      setHits((await api.searchMemory(text, 20)).hits);
      setSearched(true);
    } catch {
      setHits([]);
    } finally {
      setSearching(false);
    }
  }, []);

  // Debounced so a fast typist does not fire a search per keystroke.
  useEffect(() => {
    const id = window.setTimeout(() => void search(query), 220);
    return () => window.clearTimeout(id);
  }, [query, search]);

  const byType = status?.vault.byType ?? {};

  return (
    <div className="modal-scrim" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal memory-modal" role="dialog" aria-modal="true" aria-label="Memory">
        <header className="modal-head">
          <h2 className="modal-title">Memory</h2>
          <p className="modal-sub">
            {status
              ? `${status.vault.notes} notes in your vault. Edit them in Obsidian and Helios follows.`
              : 'Loading…'}
          </p>
          <button className="modal-close" onClick={onClose}>
            Close
          </button>
        </header>

        <div className="memory-search">
          <span className="memory-search-icon" aria-hidden="true">
            ⌕
          </span>
          <input
            ref={input}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search everything Helios remembers"
            aria-label="Search memory"
            autoComplete="off"
            spellCheck={false}
          />
          {searching ? <span className="memory-searching label">searching</span> : null}
        </div>

        <div className="modal-body">
          {hits.length > 0 ? (
            <ul className="memory-hits">
              {hits.map((hit) => (
                <li key={hit.id} className="memory-hit">
                  <div className="memory-hit-head">
                    <span className="memory-hit-title">{hit.title}</span>
                    <span className="memory-hit-type label">{hit.type}</span>
                    {hit.privacy === 'private' ? (
                      <span className="memory-private mono" title="Never sent to a cloud model">
                        private
                      </span>
                    ) : null}
                    <span className="memory-hit-via mono">{hit.via}</span>
                  </div>
                  <p className="memory-hit-snippet">{hit.snippet}</p>
                  <p className="memory-hit-path mono">{hit.path}</p>
                </li>
              ))}
            </ul>
          ) : searched ? (
            <p className="memory-empty">
              Nothing matches “{query}”. Memory only holds what has been written to the
              vault — conversations, and anything Helios was asked to remember.
            </p>
          ) : (
            <div className="memory-overview">
              <div className="memory-types">
                {Object.entries(byType).map(([type, count]) => (
                  <div key={type} className="memory-type">
                    <span className="memory-type-count display">{count}</span>
                    <span className="label">{type}</span>
                  </div>
                ))}
              </div>

              {status ? (
                <dl className="memory-facts">
                  <div>
                    <dt className="label">Vault</dt>
                    <dd className="mono">{status.vault.folder}</dd>
                  </div>
                  <div>
                    <dt className="label">Links</dt>
                    <dd className="mono">{status.vault.links} wikilinks</dd>
                  </div>
                  <div>
                    <dt className="label">Private notes</dt>
                    <dd className="mono">{status.vault.private}</dd>
                  </div>
                  <div>
                    <dt className="label">Semantic search</dt>
                    <dd className="mono">
                      {status.semanticSearch
                        ? `${status.index.embedded} notes indexed`
                        : 'off — needs an embedding provider'}
                    </dd>
                  </div>
                </dl>
              ) : null}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
