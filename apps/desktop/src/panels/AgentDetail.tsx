/**
 * What one agent can actually do.
 *
 * Agents are not invoked by name — you ask for an outcome and the Planner picks the
 * skills — so a roster of fourteen lit dots reads as fourteen things that do nothing.
 * This is the answer to "how do I use the others": what it owns, and what to say.
 *
 * Clicking an example sends it, because the shortest path from "what does this do" to
 * "oh, that" is doing it.
 */

import { useEffect, useMemo, useState } from 'react';

import { api } from '../lib/api';
import type { AgentSnapshot, SkillInfo } from '../lib/types';
import type { Helios } from '../lib/useHelios';
import './AgentDetail.css';

export function AgentDetail({
  agent,
  helios,
  onClose,
}: {
  agent: AgentSnapshot;
  helios: Helios;
  onClose: () => void;
}) {
  const [skills, setSkills] = useState<SkillInfo[]>([]);

  useEffect(() => {
    api.skills().then((r) => setSkills(r.skills)).catch(() => setSkills([]));
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const owned = useMemo(
    () => skills.filter((s) => s.agent === agent.id).sort((a, b) => a.level - b.level),
    [skills, agent.id],
  );

  const run = (text: string) => {
    onClose();
    void helios.send(text);
  };

  return (
    <section className="detail panel">
      <header>
        <span className="detail-glyph" aria-hidden="true">
          {agent.glyph}
        </span>
        <div>
          <p className="detail-name">{agent.name}</p>
          <p className="detail-state label">{agent.state}</p>
        </div>
        <button className="detail-close label" onClick={onClose}>
          Close
        </button>
      </header>

      <p className="detail-summary">{agent.error ?? agent.summary}</p>

      {agent.examples.length > 0 ? (
        <>
          <p className="label detail-heading">Try saying</p>
          <ul className="detail-examples">
            {agent.examples.map((example) => (
              <li key={example}>
                <button className="detail-example" onClick={() => run(example)}>
                  “{example}”
                </button>
              </li>
            ))}
          </ul>
        </>
      ) : null}

      <p className="label detail-heading">
        {owned.length > 0 ? `${owned.length} skills` : 'No skills of its own'}
      </p>
      {owned.length > 0 ? (
        <ul className="detail-skills">
          {owned.map((skill) => (
            <li key={skill.name}>
              <span className="detail-skill-name mono">{skill.name}</span>
              <span className={`detail-skill-level mono level-${skill.level}`}>
                L{skill.level}
              </span>
              <span className="detail-skill-desc">{skill.description}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="detail-note">
          This one works in the background — it watches and reports rather than being
          asked for things directly.
        </p>
      )}
    </section>
  );
}
