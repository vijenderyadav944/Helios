import { useEffect, useState } from 'react';

import { AgentOrbit } from './panels/AgentOrbit';
import { Connections } from './panels/Connections';
import { Ecliptic } from './panels/Ecliptic';
import { MemoryBrowser } from './panels/MemoryBrowser';
import { Palette } from './panels/Palette';
import { Rail } from './panels/Rail';
import { SignalColumn } from './panels/SignalColumn';
import { Stage } from './panels/Stage';
import type { StageView } from './panels/Stage';
import { VoiceConsole } from './panels/VoiceConsole';
import { useHelios } from './lib/useHelios';

type Overlay = 'palette' | 'connections' | 'voice' | 'memory' | null;

const SHORTCUTS: { match: (e: KeyboardEvent) => boolean; overlay: Overlay }[] = [
  { match: (e) => mod(e) && e.key.toLowerCase() === 'k', overlay: 'palette' },
  { match: (e) => mod(e) && e.key.toLowerCase() === 'm', overlay: 'memory' },
  { match: (e) => mod(e) && e.shiftKey && e.key.toLowerCase() === 'h', overlay: 'voice' },
];

const mod = (e: KeyboardEvent) => e.ctrlKey || e.metaKey;

export function App() {
  const helios = useHelios();
  const [overlay, setOverlay] = useState<Overlay>(null);
  const [view, setView] = useState<StageView>('corona');
  const [agent, setAgent] = useState<string | null>(null);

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

      {overlay === 'memory' ? <MemoryBrowser onClose={close} /> : null}
      {overlay === 'voice' ? <VoiceConsole onClose={close} /> : null}
    </>
  );
}
