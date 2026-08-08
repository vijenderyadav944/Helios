import { useEffect, useState } from 'react';

import { AgentOrbit } from './panels/AgentOrbit';
import { Connections } from './panels/Connections';
import { Ecliptic } from './panels/Ecliptic';
import { Marketplace } from './panels/Marketplace';
import { MemoryBrowser } from './panels/MemoryBrowser';
import { Palette } from './panels/Palette';
import { Rail } from './panels/Rail';
import { SignalColumn } from './panels/SignalColumn';
import { Stage } from './panels/Stage';
import type { StageView } from './panels/Stage';
import { VoiceConsole } from './panels/VoiceConsole';
import { useHelios } from './lib/useHelios';

type Overlay = 'palette' | 'connections' | 'voice' | 'memory' | 'workers' | null;

const SHORTCUTS: { match: (e: KeyboardEvent) => boolean; overlay: Overlay }[] = [
  { match: (e) => mod(e) && e.key.toLowerCase() === 'k', overlay: 'palette' },
  { match: (e) => mod(e) && e.key.toLowerCase() === 'm', overlay: 'memory' },
  { match: (e) => mod(e) && e.shiftKey && e.key.toLowerCase() === 'w', overlay: 'workers' },
  { match: (e) => mod(e) && e.shiftKey && e.key.toLowerCase() === 'h', overlay: 'voice' },
];

const mod = (e: KeyboardEvent) => e.ctrlKey || e.metaKey;

// The URL is a way in, not just decoration. Without this every address showed the same
// screen, so a link to the workers panel could not exist and `#workers` did nothing.
// Aliases included because people type the word they have in their head.
const ROUTES: Record<string, Overlay> = {
  workers: 'workers',
  marketplace: 'workers',
  market: 'workers',
  store: 'workers',
  memory: 'memory',
  connections: 'connections',
  providers: 'connections',
  voice: 'voice',
};

const overlayFromHash = (): Overlay =>
  ROUTES[window.location.hash.replace(/^#\/?/, '').toLowerCase()] ?? null;

export function App() {
  const helios = useHelios();
  const [overlay, setOverlay] = useState<Overlay>(overlayFromHash);
  const [view, setView] = useState<StageView>('corona');
  const [agent, setAgent] = useState<string | null>(null);

  // The address bar and the buttons drive the same state, in both directions: opening a
  // panel makes the URL shareable, and pasting a URL opens the panel.
  useEffect(() => {
    const target = overlay && overlay !== 'palette' ? `#${overlay}` : '';
    if ((window.location.hash || '') !== target) {
      const url = target || window.location.pathname + window.location.search;
      window.history.replaceState(null, '', url);
    }
  }, [overlay]);

  useEffect(() => {
    const onHash = () => setOverlay(overlayFromHash());
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (mod(event) && event.key.toLowerCase() === 'o') {
        event.preventDefault();
        setView((v) => (v === 'corona' ? 'orrery' : 'corona'));
        return;
      }
      for (const shortcut of SHORTCUTS) {
        if (shortcut.match(event)) {
          event.preventDefault();
          setOverlay((current) => (current === shortcut.overlay ? null : shortcut.overlay));
          return;
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const close = () => setOverlay(null);

  return (
    <>
      <div className="horizon" aria-hidden="true" />

      <div className="app">
        <Rail
          helios={helios}
          view={view}
          onToggleView={() => setView((v) => (v === 'corona' ? 'orrery' : 'corona'))}
          onOpenConnections={() => setOverlay('connections')}
          onOpenVoice={() => setOverlay('voice')}
          onOpenMemory={() => setOverlay('memory')}
          onOpenWorkers={() => setOverlay('workers')}
        />
        <AgentOrbit helios={helios} selected={agent} onSelect={setAgent} />
        <Stage helios={helios} view={view} />
        <SignalColumn
          helios={helios}
          onOpenConnections={() => setOverlay('connections')}
          selectedAgent={agent}
          onClearAgent={() => setAgent(null)}
        />
        <Ecliptic helios={helios} />
      </div>

      {overlay === 'palette' ? (
        <Palette
          helios={helios}
          onClose={close}
          onOpenConnections={() => setOverlay('connections')}
          onOpenVoice={() => setOverlay('voice')}
          onOpenMemory={() => setOverlay('memory')}
        />
      ) : null}

      {overlay === 'connections' ? (
        <Connections
          onClose={() => {
            close();
            void helios.refresh();
          }}
        />
      ) : null}

      {overlay === 'workers' ? <Marketplace onClose={close} /> : null}
      {overlay === 'memory' ? <MemoryBrowser onClose={close} /> : null}
      {overlay === 'voice' ? <VoiceConsole onClose={close} /> : null}
    </>
  );
}
