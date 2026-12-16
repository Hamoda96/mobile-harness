import {
  ArrowLeftRight,
  Check,
  ChevronDown,
  ChevronUp,
  PhoneCall,
  Sparkles,
  Workflow,
  X,
  Zap,
} from "lucide-react";
import { useState } from "react";
import { OfficeFloor } from "./OfficeFloor";
import type { Hub, Send, State } from "./types";

export const names: Record<string, string> = {
  lead: "Lead",
  planner: "Planner",
  implementer: "Implementer",
  gates: "Quality gates",
  qa: "QA reviewer",
  tester: "Device tester",
};

const colors: Record<string, string> = {
  lead: "#c5a265",
  planner: "#6e8fb2",
  implementer: "#4d9b84",
  gates: "#c49352",
  qa: "#b57a8c",
  tester: "#6199a2",
};

const activity: Record<string, string> = {
  lead: "Responding…",
  planner: "Preparing plan…",
  implementer: "Editing files…",
  gates: "Running checks…",
  qa: "Reviewing diff…",
  tester: "Testing app…",
};

const handoffNote: Record<string, string> = {
  lead: "Directing the studio",
  planner: "Briefing Planner",
  implementer: "Calling Implementer",
  gates: "Running quality gates",
  qa: "Calling QA reviewer",
  tester: "Watching device test",
};

const SWITCHABLE = new Set(["lead", "planner", "implementer", "qa"]);
const MODES = [
  [
    "auto",
    "Auto",
    "Analyzes each task's scope & risk (0 tokens) and picks Fast, Balanced, or Thorough",
  ],
  [
    "fast",
    "Fast",
    "Single warm agent + zero-token gates for S & M (lowest tokens)",
  ],
  ["balanced", "Balanced", "Zero-MCP sub-agents, delta resume & compact diffs"],
  ["thorough", "Thorough", "Full diffs, full effort & cross-vendor QA"],
] as const;

export function Bot({ role }: { role: string }) {
  const color = colors[role] || "#c5a265";
  return (
    <svg aria-hidden viewBox="0 0 112 86" className="bot" fill="none">
      <ellipse
        cx="56"
        cy="77"
        rx="41"
        ry="5.5"
        fill="currentColor"
        opacity=".08"
      />
      <path d="M39 60Q39 42 56 42T73 60" fill={color} opacity=".92" />
      <path d="M56 16V8" stroke={color} strokeWidth="2.6" />
      <circle cx="56" cy="6.5" r="3.6" fill={color} />
      <rect x="27" y="26" width="58" height="15" rx="7" fill={color} />
      <rect x="31" y="14" width="50" height="35" rx="16" fill={color} />
      <rect
        x="32.5"
        y="15.5"
        width="47"
        height="31"
        rx="14.5"
        fill="white"
        opacity=".24"
      />
      <rect x="37" y="20" width="38" height="22" rx="10" fill="#181a20" />
      <g stroke={color} strokeWidth="3.6" strokeLinecap="round">
        <path d="M49 28.5v5m14-5v5" />
      </g>
      <path
        d="M9 69 25 56H87L103 69V74Q103 78 96 78H16Q9 78 9 74Z"
        fill="var(--rim)"
      />
      <path
        d="M9 69 25 56H87L103 69Q103 72 96 72H16Q9 72 9 69"
        fill="var(--desk)"
      />
    </svg>
  );
}

export function Stage({
  state,
  focus,
  channel = "lead",
  select,
  hub,
  send,
}: {
  state: State;
  focus: string;
  channel?: string;
  select: (s: string) => void;
  hub?: Hub;
  send?: Send;
}) {
  const [collapsed, set] = useState(false);
  const [editing, setEditing] = useState("");
  const task = state.task;

  const activeRole = state.roles.find((r) => r.active);
  const waitingPlanner = ["plan_ready", "awaiting_answers"].includes(
    task?.state || "",
  );
  const onCall = Boolean(
    (activeRole && activeRole.role !== "lead") || waitingPlanner,
  );

  const statusLabel = waitingPlanner
    ? "Needs your approval"
    : activeRole
      ? handoffNote[activeRole.role] || "Coordinating team"
      : editing
        ? `Configuring ${names[editing] || editing}`
        : "Studio floor active";

  const selectedRole = state.roles.find((r) => r.role === editing);
  const canSwitch = Boolean(
    selectedRole && hub && send && SWITCHABLE.has(selectedRole.role),
  );
  const locked = state.busy || state.working;
  const providerProfiles =
    selectedRole && hub
      ? hub.agents.filter((a) => a.provider === selectedRole.provider)
      : [];

  const handlePick = (roleName: string, toggleSwitcher = false) => {
    select(roleName);
    if (toggleSwitcher && SWITCHABLE.has(roleName) && hub && send) {
      setEditing((prev) => (prev === roleName ? "" : roleName));
    } else if (!SWITCHABLE.has(roleName)) {
      setEditing("");
    }
  };

  return (
    <section className={"stage " + (collapsed ? "collapsed" : "")}>
      <div className="stageHeader">
        <button
          className="stageTitle flex items-center gap-2"
          onClick={() => set(!collapsed)}
          aria-expanded={!collapsed}
        >
          <Workflow size={16} />
          Studio floor
          <span className="muted">
            {state.roles.filter((r) => r.active).length} working
          </span>
          {collapsed ? <ChevronDown /> : <ChevronUp />}
        </button>

        {!collapsed && (
          <div className="stageControls">
            {hub && send && (
              <div
                className="modeSwitch"
                role="group"
                aria-label="Token efficiency mode"
              >
                <Zap size={12} aria-hidden />
                {MODES.map(([id, label, tip]) => {
                  const active = (hub.efficiency || "balanced") === id;
                  return (
                    <button
                      key={id}
                      type="button"
                      title={tip}
                      disabled={locked}
                      className={active ? "chosen" : ""}
                      onClick={() =>
                        void send("switch", { kind: "efficiency", target: id })
                      }
                    >
                      {label}
                    </button>
                  );
                })}
              </div>
            )}
            <span className="studioBadge">
              {onCall ? <PhoneCall size={13} /> : <Sparkles size={13} />}
              {statusLabel}
            </span>
          </div>
        )}
      </div>

      {!collapsed && (
        <div className="studioScene">
          <OfficeFloor
            roles={state.roles}
            activeChannel={channel}
            waitingPlanner={waitingPlanner}
            taskState={task?.state}
            onPick={(role) => handlePick(role, role === channel)}
          />

          <div className="roster">
            {state.roles.map((r) => {
              const detail =
                [r.provider, r.profile, r.model].filter(Boolean).join(" / ") ||
                "Local · 0 tokens";
              const waiting = r.role === "planner" && waitingPlanner;
              const switchable = SWITCHABLE.has(r.role) && Boolean(hub && send);
              return (
                <button
                  key={r.role}
                  className={
                    "rosterChip " +
                    (r.active ? "running " : "") +
                    (channel === r.role || focus === r.role || editing === r.role
                      ? "selected "
                      : "")
                  }
                  onClick={() => handlePick(r.role, true)}
                  title={
                    switchable
                      ? `${detail} — click to open chat or switch agent`
                      : detail
                  }
                >
                  <span
                    className="roleDot"
                    style={{ background: colors[r.role] || "var(--accent)" }}
                  />
                  <span className="rosterInfo">
                    <strong>{names[r.role]}</strong>
                    <small dir="ltr">{detail}</small>
                  </span>
                  <small
                    className={
                      "rosterState " +
                      (r.active ? "green" : waiting ? "amber" : "")
                    }
                  >
                    {r.active
                      ? activity[r.role]
                      : waiting
                        ? "Needs you"
                        : "Idle"}
                  </small>
                  {switchable && (
                    <ArrowLeftRight size={11} className="rosterSwap" />
                  )}
                </button>
              );
            })}
          </div>

          {canSwitch && selectedRole && hub && send && (
            <div
              className="deskSwitcher"
              role="region"
              aria-label="Switch agent"
            >
              <div className="switcherTop">
                <strong>
                  {names[selectedRole.role]}
                  <span className="muted">
                    {locked
                      ? " · finish active run to switch"
                      : " · switch provider or account"}
                  </span>
                </strong>
                <button
                  aria-label="Close agent switcher"
                  onClick={() => setEditing("")}
                >
                  <X size={14} />
                </button>
              </div>
              <div className="switcherGroups">
                <div className="switcherGroup">
                  <span className="switcherLabel">Agent</span>
                  <div className="switcherPills">
                    {hub.allowed.map((prov) => {
                      const active = selectedRole.provider === prov;
                      return (
                        <button
                          key={prov}
                          className={active ? "chip" : "secondary"}
                          disabled={locked}
                          onClick={() =>
                            void send("switch", {
                              kind: "role",
                              role: selectedRole.role,
                              target: prov,
                            })
                          }
                        >
                          <span className={"provider " + prov}>
                            {prov[0].toUpperCase()}
                          </span>
                          {prov}
                          {active && <Check size={13} />}
                        </button>
                      );
                    })}
                  </div>
                </div>

                {providerProfiles.length > 0 && (
                  <div className="switcherGroup">
                    <span className="switcherLabel">Account</span>
                    <div className="switcherPills">
                      {providerProfiles.map((p) => (
                        <button
                          key={p.provider + p.id}
                          className={p.active ? "chip" : "secondary"}
                          disabled={locked}
                          onClick={() =>
                            void send("switch", {
                              kind: "role",
                              role: selectedRole.role,
                              target: p.provider,
                              profile: p.id,
                            })
                          }
                        >
                          <span>{p.id || "Default"}</span>
                          {p.email && (
                            <small className="inlineEmail" dir="ltr">
                              {p.email}
                            </small>
                          )}
                          {p.active && <Check size={13} />}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      )}

      <div className="track">
        {[...state.roles.map((r) => r.role), "review_ready"].map((role) => (
          <span
            key={role}
            className={
              state.roles.find((r) => r.role === role)?.active ||
              role === task?.state ||
              (role === "planner" && waitingPlanner)
                ? "current"
                : ""
            }
          >
            {names[role] || "Review ready"}
          </span>
        ))}
      </div>
    </section>
  );
}
