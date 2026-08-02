/**
 * Command palette.
 *
 * Doubles as the honest answer to "what can this thing actually do to my machine?" —
 * it lists every registered skill with the permission level it costs, because a
 * capability list is only reassuring if it is the real one.
 *
 * Typing anything that is not a match sends it as a command, so the palette is also
 * the fastest way to give Helios an instruction without reaching for the mouse.
 */

import { useEffect, useMemo, useRef, useState } from 'react';

import { api } from '../lib/api';
import type { SkillInfo } from '../lib/types';
import type { Helios } from '../lib/useHelios';
import './Modal.css';
import './Palette.css';

interface Action {
  id: string;
  label: string;
  hint: string;
  level?: number;
  run: () => void;
}

interface Props {
  helios: Helios;
  onClose: () => void;
  onOpenConnections: () => void;
  onOpenVoice: () => void;
  onOpenMemory: () => void;
}

export function Palette({ helios, onClose, onOpenConnections, onOpenVoice, onOpenMemory }: Props) {
  const [query, setQuery] = useState('');
  const [skills, setSkills] = useState<SkillInfo[]>([]);
  const [cursor, setCursor] = useState(0);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    api.skills().then((r) => setSkills(r.skills)).catch(() => setSkills([]));
    input.current?.focus();
  }, []);

  const actions = useMemo<Action[]>(
    () => [
      {
        id: 'connections',
        label: 'Connections',
        hint: 'Connect an AI provider, choose routing',
        run: () => {
          onClose();
          onOpenConnections();
        },
      },
      {
        id: 'memory',
        label: 'Memory',
        hint: 'Search the vault',
        run: () => {
          onClose();
          onOpenMemory();
        },
      },
      {
        id: 'voice',
        label: 'Voice',
        hint: 'Speech engines and wake word',
        run: () => {
          onClose();
          onOpenVoice();
        },
      },
      {
        id: 'undo',
        label: 'Undo last action',
        hint: 'Reverse the most recent change',
        run: () => {
          void api.undo().then(() => helios.refresh());
          onClose();
        },
      },
    ],
    [helios, onClose, onOpenConnections, onOpenMemory, onOpenVoice],
  );

  const needle = query.trim().toLowerCase();

  const matchedActions = actions.filter(
    (a) => !needle || a.label.toLowerCase().includes(needle) || a.hint.toLowerCase().includes(needle),
  );

  const matchedSkills = skills.filter(
    (s) =>
      !needle ||
      s.name.toLowerCase().includes(needle) ||
      s.description.toLowerCase().includes(needle),
  );

  const sendCommand = () => {
    const text = query.trim();
    if (!text) return;
    onClose();
    void helios.send(text);
  };

  const rows: Action[] = [
    ...matchedActions,
    ...(needle
      ? [
          {
            id: 'send',
            label: `Ask Helios: “${query.trim()}”`,
            hint: 'Send as a command',
            run: sendCommand,
          },
        ]
      : []),
  ];

  useEffect(() => setCursor(0), [query]);

  const onKeyDown = (event: React.KeyboardEvent) => {
    if (event.key === 'Escape') {
      onClose();
    } else if (event.key === 'ArrowDown') {
      event.preventDefault();
      setCursor((c) => Math.min(c + 1, Math.max(rows.length - 1, 0)));
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      setCursor((c) => Math.max(c - 1, 0));
    } else if (event.key === 'Enter') {
      event.preventDefault();
      (rows[cursor] ?? rows[0])?.run();
    }
  };

  return (
    <div className="modal-scrim palette-scrim" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className="palette" role="dialog" aria-modal="true" aria-label="Command palette">
        <div className="palette-input">
          <span className="palette-sigil" aria-hidden="true">
            ⌁
          </span>
          <input
            ref={input}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder="Type a command, or search what Helios can do"
            aria-label="Command palette"
            autoComplete="off"
            spellCheck={false}
          />
        </div>

        <div className="palette-body">
          {rows.length > 0 ? (
            <ul className="palette-rows">
              {rows.map((action, index) => (
                <li key={action.id}>
                  <button
                    className={`palette-row ${index === cursor ? 'is-active' : ''}`}
                    onMouseEnter={() => setCursor(index)}
                    onClick={action.run}
                  >
                    <span className="palette-row-label">{action.label}</span>
                    <span className="palette-row-hint">{action.hint}</span>
                  </button>
                </li>
              ))}
            </ul>
          ) : null}

          <div className="palette-section">
            <span className="label">
              {needle ? `Skills matching “${query.trim()}”` : 'What Helios can do'}
            </span>
            {matchedSkills.length === 0 ? (
              <p className="palette-none">No skill matches that.</p>
            ) : (
              <ul className="palette-skills">
                {matchedSkills.map((s) => (
                  <li key={s.name} className="palette-skill">
                    <span className="palette-skill-name mono">{s.name}</span>
                    <span className="palette-skill-desc">{s.description}</span>
                    <span className={`palette-skill-level mono level-${s.level}`} title={s.levelLabel}>
                      L{s.level}
                    </span>
                  </li>
                ))}
              </ul>
            )}
            <p className="palette-foot label">
              Helios asks before anything at level 2 or above
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}
