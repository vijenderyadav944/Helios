export type Severity = 'info' | 'warn' | 'critical';
export type AgentState =
  | 'offline'
  | 'idle'
  | 'working'
  | 'degraded'
  | 'planned';

export interface Alert {
  id: string;
  severity: Severity;
  title: string;
  detail: string;
  agent: string;
}

export interface AgentSnapshot {
  id: string;
  name: string;
  glyph: string;
  summary: string;
  sector: number;
  state: AgentState;
  error: string | null;
  implemented: boolean;
  examples: string[];
}

export interface DiskReading {
  mount: string;
  device: string;
  fstype: string;
  percent: number;
  used: number;
  free: number;
  total: number;
}

export interface GpuReading {
  name: string;
  load: number;
  memUsedMb: number;
  memTotalMb: number;
  memPercent: number;
  temp: number;
}

export interface HealthReading {
  ts: number;
  cpu: {
    percent: number;
    cores: number;
    threads: number;
    freqMhz: number | null;
    perCore: number[];
  };
  memory: {
    percent: number;
    used: number;
    total: number;
    available: number;
    swapPercent: number;
  };
  disks: DiskReading[];
  network: {
    sentRate: number;
    recvRate: number;
    sentTotal: number;
    recvTotal: number;
  };
  battery: { percent: number; plugged: boolean; secsLeft: number | null } | null;
  gpus: GpuReading[];
  thermal: { cpuTemp: number | null };
  processes: number;
  uptime: number;
  score?: number;
  alerts?: Alert[];
}

export interface PermissionPrompt {
  requestId: string;
  capability: string;
  level: number;
  levelLabel: string;
  actor: string;
  summary: string;
  detail: Record<string, unknown>;
  reversible: boolean;
  timeout: number;
}

export interface PendingQuestion {
  id: string;
  text: string;
  options: string[];
  askedBy: string;
  askedAt: number;
  timeout: number;
}

export interface ProviderInfo {
  id: string;
  name: string;
  adapter: string;
  tier: 0 | 1 | 2;
  isLocal: boolean;
  needsKey: boolean;
  capabilities: string[];
  docs: string;
  note: string;
  requires: string[];
  editableUrl: boolean;
  baseUrl: string;
  defaultModel: string | null;
  enabled: boolean;
  configured: boolean;
  keyPreview: string | null;
}

export interface EngineInfo {
  id: string;
  name: string;
  tier: number;
  ready: boolean;
  reason: string;
  note: string;
  models?: string[];
  voices?: string[];
  defaultModel?: string;
  defaultVoice?: string;
  format?: string;
}

export interface VoiceStatus {
  enabled: boolean;
  listening: boolean;
  wakeWordEnabled: boolean;
  wakeWord: string;
  pushToTalk: boolean;
  stt: { provider: string; model: string };
  tts: { provider: string; voice: string; speed: number };
  engines: {
    stt: Record<string, EngineInfo>;
    tts: Record<string, EngineInfo>;
    wake: { ready: boolean; reason: string };
  };
}

export type StepStatus = 'pending' | 'running' | 'done' | 'failed' | 'skipped';

export interface PlanStep {
  id: string;
  skill: string;
  args: Record<string, unknown>;
  why: string;
  summary: string;
  level: number;
  levelLabel: string;
  status: StepStatus;
  error: string | null;
}

export interface Plan {
  id: string;
  goal: string;
  rationale: string;
  risk: number;
  needsApproval: boolean;
  approved: boolean;
  status: 'proposed' | 'running' | 'completed' | 'failed' | 'declined';
  created: number;
  steps: PlanStep[];
}

export interface SkillInfo {
  name: string;
  capability: string;
  agent: string;
  description: string;
  level: number;
  levelLabel: string;
  reversible: boolean;
}

export interface MemoryStatus {
  vault: {
    root: string;
    folder: string;
    exists: boolean;
    notes: number;
    private: number;
    links: number;
    byType: Record<string, number>;
  };
  index: {
    notes: number;
    links: number;
    embedded: number;
    private: number;
    database: string;
  };
  semanticSearch: boolean;
  obsidianDetected: string | null;
  config: { vault_path: string | null; remember_conversations: boolean };
}

export interface MemoryHit {
  id: string;
  title: string;
  type: string;
  path: string;
  privacy: string;
  snippet: string;
  score: number;
  via: string;
}

export interface StateSnapshot {
  version: string;
  uptime: number;
  agents: AgentSnapshot[];
  health: HealthReading | Record<string, never>;
  score: number | null;
  alerts: Alert[];
  providers: { id: string; name: string; tier: number; model: string | null }[];
  voice: { listening: boolean; enabled: boolean };
  permissions: { pending: PermissionPrompt[]; undoable: { auditId: string; summary: string }[] };
  questions: PendingQuestion[];
  audit: { intact: boolean; brokenAt: string | null };
}

export interface BusEvent {
  id: string;
  topic: string;
  payload: Record<string, unknown>;
  source: string;
  ts: number;
  correlationId: string | null;
}

/** A sunspot on the star: one per unresolved alert. */
export interface Spot {
  id: string;
  sector: number;
  severity: Severity;
}

/** A loop prominence: one per unit of agent work. */
export interface Flare {
  id: string;
  sector: number;
  duration: number;
  tone: 'normal' | 'danger' | 'think';
}

export interface TurnEntry {
  id: string;
  role: 'user' | 'assistant';
  text: string;
  error?: boolean;
  ts: number;
}

/** An event plotted on the day's sun-path arc. */
export interface EclipticEvent {
  id: string;
  ts: number;
  tone: 'normal' | 'danger' | 'think';
  label: string;
}
