export type Project = {
  id: string;
  name: string;
  path: string;
  platforms: string[];
  status: string;
  configured: boolean;
};
export type Role = {
  role: string;
  provider: string;
  profile: string;
  model: string | null;
  active: boolean;
};
export type Run = {
  role: string;
  provider: string;
  profile: string;
  model: string;
  status: string;
  units: number;
  cached: number;
  cost: number | null;
  duration_s: number;
  at: string;
};
export type Spend = {
  runs: Run[];
  history: {
    task: string;
    state: string;
    minutes: number;
    units: number;
    cost: number | null;
  }[];
};
export type Approval = {
  id: string;
  kind: string;
  action: string;
  agent: string;
  reason: string;
  digest: string;
  created_at: number;
};
type Finding = {
  file: string;
  line?: number;
  message?: string;
  problem?: string;
  severity: string;
};
export type Handoff = {
  frm: string;
  to: string;
  role: string;
  title: string;
  body: string;
  at: string;
};
export type ImplRun = {
  status: string;
  summary: string;
  files_changed: string[];
  tests_added: string[];
  could_not: string[];
  notes: string[];
};
export type Task = {
  revision: string;
  type: string;
  id: string;
  title: string;
  request?: string;
  state: string;
  size: string;
  updated_at: string;
  agent_files: string[];
  user_files: string[];
  blocked_reason: string;
  verified_by: string;
  questions: string[];
  counters: Record<string, number>;
  commit: string;
  plan?: {
    you_asked: string[];
    steps: { n: number; text: string; files: string[] }[];
    acceptance: { id: number; text: string; evidence: string }[];
    assumptions: string[];
    risks: string[];
  };
  qa?: {
    verdict: string;
    summary: string;
    acceptance: { id: number; status: string; evidence: string }[];
    findings: Finding[];
  };
  findings: Finding[];
  checks?: { status: string; notes?: string[] };
  device?: { status: string; summary: string };
  evidence: string[];
  implementer_runs?: ImplRun[];
  timeline?: Handoff[];
};
export type State = {
  roles: Role[];
  busy: boolean;
  working: boolean;
  partial: string;
  approvals: Approval[];
  messages: { role: string; text: string }[];
  task: Task | null;
  spend: Spend;
};
export type Agent = {
  provider: string;
  id: string;
  email: string;
  ok?: boolean | null;
  login: string;
  active: boolean;
  cooldown?: string;
};
export type Hub = {
  agents: Agent[];
  accounts: { id: string; email: string; login: string }[];
  lead: string;
  allowed: string[];
  efficiency?: "auto" | "fast" | "balanced" | "thorough";
  github: string;
  services: {
    name: string;
    family: string;
    active: boolean;
    manual: boolean;
    detail: string;
  }[];
};
export type Log = {
  kind: string;
  ts?: string;
  role?: string;
  line?: string;
  [key: string]: unknown;
};
export type Column = "backlog" | "todo" | "in_progress" | "done";
export type Card = {
  id: string;
  title: string;
  notes: string;
  column: Column;
  type: string;
  source: string;
  key: string;
  status: string;
  sprint: string;
  url: string;
  task: string;
  created_at: string;
  updated_at: string;
};
export type BoardData = {
  cards: Card[];
  source: { tool?: string; project?: string; scope?: string };
  trackers: { tool: string; server: string }[];
};
export type Send = (route: string, data: object) => Promise<boolean>;
