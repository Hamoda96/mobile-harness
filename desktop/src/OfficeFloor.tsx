import { useEffect, useRef, useState } from "react";
import type { Role } from "./types";

type Point = { x: number; y: number };
type Facing = "down" | "up" | "left" | "right";

type Station = {
  role: string;
  label: string;
  desk: Point;
  seat: Point;
  phone: Point;
  lounge: Point;
  shirt: string;
  shirtShade: string;
  pants: string;
  hair: string;
  skin: string;
  accessory: "tie" | "glasses" | "headphones" | "vest" | "scarf" | "phone";
};

const HALL_Y = 214;

const STATIONS: Record<string, Station> = {
  lead: {
    role: "lead",
    label: "Lead",
    desk: { x: 112, y: 122 },
    seat: { x: 112, y: 92 },
    phone: { x: 152, y: 118 },
    lounge: { x: 356, y: 214 },
    shirt: "#2c3547",
    shirtShade: "#1e2533",
    pants: "#1c202a",
    hair: "#2d2118",
    skin: "#f1c7a4",
    accessory: "tie",
  },
  planner: {
    role: "planner",
    label: "Planner",
    desk: { x: 326, y: 108 },
    seat: { x: 326, y: 78 },
    phone: { x: 364, y: 104 },
    lounge: { x: 280, y: 288 },
    shirt: "#4f7cac",
    shirtShade: "#3b618a",
    pants: "#2c3442",
    hair: "#4a3326",
    skin: "#f6d4b5",
    accessory: "glasses",
  },
  implementer: {
    role: "implementer",
    label: "Implementer",
    desk: { x: 526, y: 108 },
    seat: { x: 526, y: 78 },
    phone: { x: 564, y: 104 },
    lounge: { x: 408, y: 292 },
    shirt: "#2f8f72",
    shirtShade: "#226c56",
    pants: "#242c37",
    hair: "#1b1d24",
    skin: "#e3b189",
    accessory: "headphones",
  },
  gates: {
    role: "gates",
    label: "Gates",
    desk: { x: 716, y: 108 },
    seat: { x: 716, y: 78 },
    phone: { x: 754, y: 104 },
    lounge: { x: 534, y: 286 },
    shirt: "#c78636",
    shirtShade: "#9c6624",
    pants: "#2b303a",
    hair: "#5b412e",
    skin: "#ecc29c",
    accessory: "vest",
  },
  qa: {
    role: "qa",
    label: "QA",
    desk: { x: 862, y: 146 },
    seat: { x: 862, y: 116 },
    phone: { x: 896, y: 142 },
    lounge: { x: 644, y: 288 },
    shirt: "#b35f78",
    shirtShade: "#8c455b",
    pants: "#262834",
    hair: "#2d1f26",
    skin: "#f2cbb0",
    accessory: "scarf",
  },
  tester: {
    role: "tester",
    label: "Tester",
    desk: { x: 846, y: 286 },
    seat: { x: 846, y: 316 },
    phone: { x: 886, y: 284 },
    lounge: { x: 712, y: 286 },
    shirt: "#3f8b96",
    shirtShade: "#2d6b74",
    pants: "#252e38",
    hair: "#23262e",
    skin: "#dfa982",
    accessory: "phone",
  },
};

const CALL_COPY: Record<string, { lead: string; target: string }> = {
  planner: { lead: "Plan this task", target: "Drafting plan…" },
  implementer: { lead: "Start building!", target: "On it! Coding…" },
  gates: { lead: "Run checks", target: "Running tests…" },
  qa: { lead: "Audit the diff", target: "Reviewing diff…" },
  tester: { lead: "Test on phone", target: "Testing app…" },
};

type AgentMotion = {
  x: number;
  y: number;
  goal: "desk" | "lounge";
  walking: boolean;
  step: number;
  facing: Facing;
  waypoints: Point[];
};

function buildPath(
  from: Point,
  to: Point,
  role: string,
  toGoal: "desk" | "lounge",
): Point[] {
  const pts: Point[] = [];
  const leadDoorX = 228;
  // Exit current room/desk to main hallway
  if (Math.abs(from.y - HALL_Y) > 6) {
    if (role === "lead" && from.x < 220) {
      pts.push({ x: 112, y: 172 }, { x: leadDoorX, y: 172 }, { x: leadDoorX, y: HALL_Y });
    } else if (role === "qa" && from.x > 800 && from.y < HALL_Y) {
      pts.push({ x: 804, y: from.y }, { x: 804, y: HALL_Y });
    } else {
      pts.push({ x: from.x, y: HALL_Y });
    }
  }
  const destHallX =
    role === "lead" && toGoal === "desk"
      ? leadDoorX
      : role === "qa" && toGoal === "desk"
        ? 804
        : to.x;
  const lastX = pts.at(-1)?.x ?? from.x;
  if (Math.abs(destHallX - lastX) > 4) {
    pts.push({ x: destHallX, y: HALL_Y });
  }
  if (role === "lead" && toGoal === "desk") {
    pts.push({ x: leadDoorX, y: 172 }, { x: 112, y: 172 }, { x: to.x, y: to.y });
  } else if (role === "qa" && toGoal === "desk") {
    pts.push({ x: 804, y: to.y }, { x: to.x, y: to.y });
  } else {
    pts.push({ x: to.x, y: to.y });
  }
  return pts;
}

function initialMotion(roles: Role[]): Record<string, AgentMotion> {
  const out: Record<string, AgentMotion> = {};
  for (const r of roles) {
    const st = STATIONS[r.role];
    if (!st) continue;
    const atLounge = !r.active && (r.role === "qa" || r.role === "gates");
    const pos = atLounge ? st.lounge : st.seat;
    out[r.role] = {
      x: pos.x,
      y: pos.y,
      goal: atLounge ? "lounge" : "desk",
      walking: false,
      step: 0,
      facing: r.role === "tester" && !atLounge ? "up" : "down",
      waypoints: [],
    };
  }
  return out;
}

function HumanSprite({
  st,
  motion,
  active,
  onPhone,
  waiting,
  selected,
}: {
  st: Station;
  motion: AgentMotion;
  active: boolean;
  onPhone: boolean;
  waiting: boolean;
  selected: boolean;
}) {
  const phase = motion.walking ? Math.sin(motion.step * 0.45) : 0;
  const legL = phase * 3.5;
  const legR = -phase * 3.5;
  const armSwing = phase * 2.6;
  const bob = motion.walking ? Math.abs(phase) * -2 : 0;
  const typing = active && !motion.walking && !onPhone;
  const lookX =
    motion.facing === "left" ? -1.8 : motion.facing === "right" ? 1.8 : 0;
  const facingUp = motion.facing === "up";

  return (
    <g
      className={
        "emp " +
        (active ? "emp-active " : "") +
        (typing ? "emp-typing " : "") +
        (onPhone ? "emp-phone " : "") +
        (selected ? "emp-selected" : "")
      }
      transform={`translate(${motion.x.toFixed(1)}, ${(motion.y + bob).toFixed(1)})`}
    >
      {/* Crisp ground shadow */}
      <ellipse cx="0" cy="17" rx="11" ry="4" fill="#18202c" opacity=".24" />

      {/* Highlight ring for active / selected / waiting */}
      {(active || selected || waiting) && (
        <ellipse
          cx="0"
          cy="16"
          rx="16"
          ry="6"
          fill="none"
          stroke={
            active ? "#1f9d6c" : waiting ? "#d98218" : "#9c7036"
          }
          strokeWidth="2"
          className="emp-ring"
        />
      )}

      {/* Legs & Shoes */}
      <g shapeRendering="crispEdges">
        <rect
          x="-6"
          y={8 + legL}
          width="5"
          height="7"
          fill={st.pants}
        />
        <rect
          x="-6.5"
          y={14 + legL}
          width="5.5"
          height="3"
          fill="#1a1d24"
        />
        <rect
          x="1"
          y={8 + legR}
          width="5"
          height="7"
          fill={st.pants}
        />
        <rect
          x="1"
          y={14 + legR}
          width="5.5"
          height="3"
          fill="#1a1d24"
        />

        {/* Torso / Outfit with pixel shading */}
        <rect x="-9" y="-3" width="18" height="12" rx="2" fill={st.shirt} />
        <rect x="-9" y="5" width="18" height="4" fill={st.shirtShade} />
        {/* Crisp outline */}
        <rect
          x="-9"
          y="-3"
          width="18"
          height="12"
          rx="2"
          fill="none"
          stroke="#1b2230"
          strokeWidth="1.2"
        />

        {/* Role Outfit Detail */}
        {st.accessory === "tie" && !facingUp && (
          <>
            <rect x="-3" y="-3" width="6" height="4" fill="#f7f8fa" />
            <rect x="-1" y="-1" width="2" height="7" fill="#d9a653" />
          </>
        )}
        {st.accessory === "vest" && !facingUp && (
          <>
            <rect x="-8" y="-3" width="4" height="11" fill="#3a4559" />
            <rect x="4" y="-3" width="4" height="11" fill="#3a4559" />
          </>
        )}
        {st.accessory === "scarf" && !facingUp && (
          <rect x="-7" y="-3" width="14" height="3" fill="#f6e6ec" />
        )}

        {/* Left Arm */}
        <rect
          className="emp-arm-l"
          x="-13"
          y={-2 - armSwing}
          width="4"
          height="9"
          rx="1.5"
          fill={st.shirt}
          stroke="#1b2230"
          strokeWidth="1"
        />
        <rect
          className="emp-arm-l"
          x="-13"
          y={5 - armSwing}
          width="4"
          height="3"
          fill={st.skin}
        />

        {/* Right Arm — lifts handset to ear during phone call! */}
        {onPhone ? (
          <g>
            <rect
              x="9"
              y="-10"
              width="4"
              height="10"
              rx="1.5"
              fill={st.shirt}
              stroke="#1b2230"
              strokeWidth="1"
            />
            <rect x="9" y="-12" width="4" height="3" fill={st.skin} />
            {/* Desk Phone Handset raised to ear */}
            <rect
              x="8.5"
              y="-18"
              width="5"
              height="11"
              rx="2"
              fill="#1b2230"
              stroke="#d9a653"
              strokeWidth="1.2"
            />
            <path
              d="M15.5 -16 Q19 -12.5 15.5 -9"
              fill="none"
              stroke="#c9882b"
              strokeWidth="1.6"
              strokeLinecap="round"
              className="phone-wave"
            />
            <path
              d="M18.5 -18 Q23 -12.5 18.5 -7"
              fill="none"
              stroke="#c9882b"
              strokeWidth="1.2"
              strokeLinecap="round"
              className="phone-wave"
            />
          </g>
        ) : (
          <>
            <rect
              className="emp-arm-r"
              x="9"
              y={-2 + armSwing}
              width="4"
              height="9"
              rx="1.5"
              fill={st.shirt}
              stroke="#1b2230"
              strokeWidth="1"
            />
            <rect
              className="emp-arm-r"
              x="9"
              y={5 + armSwing}
              width="4"
              height="3"
              fill={st.skin}
            />
          </>
        )}

        {/* Head (expressive pixel-art portrait) */}
        <rect
          x="-8.5"
          y="-18"
          width="17"
          height="15"
          rx="4"
          fill={st.skin}
          stroke="#1b2230"
          strokeWidth="1.2"
        />
        {/* Hair */}
        {facingUp ? (
          <rect x="-9" y="-19.5" width="18" height="14" rx="4" fill={st.hair} />
        ) : (
          <>
            <rect x="-9" y="-20" width="18" height="7" rx="3" fill={st.hair} />
            <rect x="-9" y="-16" width="3" height="5" fill={st.hair} />
            <rect x="6" y="-16" width="3" height="5" fill={st.hair} />
            {/* Hair shine */}
            <rect x="-5" y="-18.5" width="6" height="1.8" fill="#ffffff" opacity=".2" />
          </>
        )}

        {/* Eyes & Facial Accessories */}
        {!facingUp && (
          <g className="emp-eye">
            <rect x={-4.5 + lookX} y="-11.5" width="2.4" height="3" fill="#18202c" />
            <rect x={2.1 + lookX} y="-11.5" width="2.4" height="3" fill="#18202c" />
            {/* Subtle eye glint */}
            <rect x={-4.5 + lookX} y="-11.5" width="1" height="1" fill="#ffffff" />
            <rect x={2.1 + lookX} y="-11.5" width="1" height="1" fill="#ffffff" />
            {/* Glasses for Planner */}
            {st.accessory === "glasses" && (
              <g fill="none" stroke="#243044" strokeWidth="1.1">
                <rect x={-6 + lookX} y="-12.5" width="5" height="4.5" />
                <rect x={1 + lookX} y="-12.5" width="5" height="4.5" />
                <line x1={-1 + lookX} y1="-10.5" x2={1 + lookX} y2="-10.5" />
              </g>
            )}
          </g>
        )}

        {/* Headphones for Implementer */}
        {st.accessory === "headphones" && (
          <g>
            <path
              d="M-9.5 -12 C-9.5 -22, 9.5 -22, 9.5 -12"
              fill="none"
              stroke="#242c37"
              strokeWidth="2.2"
            />
            <rect x="-11" y="-14" width="3" height="6" rx="1" fill="#2f8f72" />
            <rect x="8" y="-14" width="3" height="6" rx="1" fill="#2f8f72" />
          </g>
        )}
      </g>
    </g>
  );
}

export function OfficeFloor({
  roles,
  activeChannel,
  waitingPlanner,
  taskState,
  onPick,
}: {
  roles: Role[];
  activeChannel: string;
  waitingPlanner: boolean;
  taskState?: string;
  onPick: (role: string) => void;
}) {
  const [motion, setMotion] = useState<Record<string, AgentMotion>>(() =>
    initialMotion(roles),
  );
  const [demoCallRole, setDemoCallRole] = useState<string>("");
  const rolesRef = useRef(roles);
  rolesRef.current = roles;
  const waitingRef = useRef(waitingPlanner);
  waitingRef.current = waitingPlanner;

  const activeNonLead = roles.find((r) => r.role !== "lead" && r.active);
  const leadActive = roles.some((r) => r.role === "lead" && r.active);
  const liveCallTarget = activeNonLead?.role || (waitingPlanner ? "planner" : "");
  const callTarget = liveCallTarget || demoCallRole;

  useEffect(() => {
    setMotion((prev) => {
      let changed = false;
      const next = { ...prev };
      for (const r of roles) {
        if (!next[r.role] && STATIONS[r.role]) {
          const st = STATIONS[r.role];
          next[r.role] = {
            x: st.seat.x,
            y: st.seat.y,
            goal: "desk",
            walking: false,
            step: 0,
            facing: r.role === "tester" ? "up" : "down",
            waypoints: [],
          };
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [roles]);

  // Send active / called employees straight back to their desks
  useEffect(() => {
    setMotion((prev) => {
      const next = { ...prev };
      let changed = false;
      for (const r of roles) {
        const st = STATIONS[r.role];
        const m = next[r.role];
        if (!st || !m) continue;
        const mustSit =
          r.active ||
          (r.role === "planner" && waitingPlanner) ||
          (Boolean(callTarget) && (r.role === "lead" || r.role === callTarget));
        if (mustSit && m.goal !== "desk") {
          next[r.role] = {
            ...m,
            goal: "desk",
            walking: true,
            waypoints: buildPath({ x: m.x, y: m.y }, st.seat, r.role, "desk"),
          };
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [roles, waitingPlanner, callTarget]);

  // Living company simulation: idle employees walk between desks, hub, and coffee bar;
  // Lead occasionally rings a desk for a brief 3.5s sync check when completely idle.
  useEffect(() => {
    const strollTimer = window.setInterval(() => {
      const currentRoles = rolesRef.current;
      const idleCandidates = currentRoles.filter(
        (r) =>
          !r.active &&
          !(r.role === "planner" && waitingRef.current) &&
          STATIONS[r.role],
      );
      if (!idleCandidates.length) return;
      const pick =
        idleCandidates[Math.floor(Math.random() * idleCandidates.length)];
      const st = STATIONS[pick.role];
      setMotion((prev) => {
        const m = prev[pick.role];
        if (!m || m.walking) return prev;
        const nextGoal = m.goal === "desk" ? "lounge" : "desk";
        const dest = nextGoal === "desk" ? st.seat : st.lounge;
        return {
          ...prev,
          [pick.role]: {
            ...m,
            goal: nextGoal,
            walking: true,
            waypoints: buildPath({ x: m.x, y: m.y }, dest, pick.role, nextGoal),
          },
        };
      });
    }, 3600);

    let clearDemo = 0;
    const syncTimer = window.setInterval(() => {
      const currentRoles = rolesRef.current;
      if (currentRoles.some((r) => r.active) || waitingRef.current) return;
      const targets = currentRoles.filter(
        (r) => r.role !== "lead" && STATIONS[r.role],
      );
      if (!targets.length) return;
      const chosen = targets[Math.floor(Math.random() * targets.length)];
      setDemoCallRole(chosen.role);
      clearDemo = window.setTimeout(() => setDemoCallRole(""), 3800);
    }, 11500);

    return () => {
      window.clearInterval(strollTimer);
      window.clearInterval(syncTimer);
      window.clearTimeout(clearDemo);
    };
  }, []);

  // Smooth 30fps corridor waypoint walker
  useEffect(() => {
    const hasWalker = Object.values(motion).some((m) => m.walking);
    if (!hasWalker) return;
    const id = window.setInterval(() => {
      setMotion((prev) => {
        let changed = false;
        const next: Record<string, AgentMotion> = { ...prev };
        for (const [role, m] of Object.entries(prev)) {
          if (!m.walking || m.waypoints.length === 0) {
            if (m.walking) {
              next[role] = {
                ...m,
                walking: false,
                facing: role === "tester" && m.goal === "desk" ? "up" : "down",
              };
              changed = true;
            }
            continue;
          }
          const target = m.waypoints[0];
          const dx = target.x - m.x;
          const dy = target.y - m.y;
          const dist = Math.hypot(dx, dy);
          const speed = 3.8;
          const facing: Facing =
            Math.abs(dx) > Math.abs(dy)
              ? dx < 0
                ? "left"
                : "right"
              : dy < 0
                ? "up"
                : "down";
          if (dist <= speed) {
            const rest = m.waypoints.slice(1);
            next[role] = {
              ...m,
              x: target.x,
              y: target.y,
              waypoints: rest,
              walking: rest.length > 0,
              facing:
                rest.length > 0
                  ? facing
                  : role === "tester" && m.goal === "desk"
                    ? "up"
                    : "down",
              step: m.step + 1,
            };
            changed = true;
          } else {
            next[role] = {
              ...m,
              x: m.x + (dx / dist) * speed,
              y: m.y + (dy / dist) * speed,
              facing,
              step: m.step + 1,
            };
            changed = true;
          }
        }
        return changed ? next : prev;
      });
    }, 33);
    return () => window.clearInterval(id);
  }, [motion]);

  const leadSt = STATIONS.lead;
  const targetSt = callTarget ? STATIONS[callTarget] : undefined;
  const leadAtDesk = Boolean(
    motion.lead && !motion.lead.walking && motion.lead.goal === "desk",
  );
  const targetAtDesk = Boolean(
    callTarget &&
      motion[callTarget] &&
      !motion[callTarget].walking &&
      motion[callTarget].goal === "desk",
  );
  const callConnected = Boolean(targetSt && leadAtDesk && targetAtDesk);

  const leadBubble = liveCallTarget
    ? waitingPlanner && liveCallTarget === "planner"
      ? "Need your OK"
      : CALL_COPY[liveCallTarget]?.lead || "Assigning task"
    : demoCallRole
      ? `Calling ${STATIONS[demoCallRole]?.label}`
      : leadActive
        ? "Replying to you…"
        : "";
  const targetBubble = liveCallTarget
    ? waitingPlanner && liveCallTarget === "planner"
      ? "Plan ready!"
      : CALL_COPY[liveCallTarget]?.target || "Working…"
    : demoCallRole
      ? "Ready!"
      : "";

  const visibleStations = roles
    .map((r) => ({ role: r, st: STATIONS[r.role] }))
    .filter((x): x is { role: Role; st: Station } => Boolean(x.st));

  const hubStatus = (taskState || "ready").replaceAll("_", " ").toUpperCase();

  return (
    <div className="floorCanvasWrap">
      <svg
        viewBox="0 0 960 352"
        className="floorSvg"
        role="img"
        aria-label="Interactive 2D daylight company office floor"
      >
        <defs>
          {/* Bright daylight tiled office floor */}
          <pattern
            id="brightTiles"
            width="24"
            height="24"
            patternUnits="userSpaceOnUse"
          >
            <rect width="24" height="24" fill="#edf1f6" />
            <rect width="12" height="12" fill="#e5ebf2" />
            <rect x="12" y="12" width="12" height="12" fill="#e5ebf2" />
            <path
              d="M24 0 H0 V24"
              fill="none"
              stroke="#d5dde7"
              strokeWidth="0.6"
            />
          </pattern>
          {/* Warm oak hardwood for Executive Office */}
          <pattern
            id="oakFloor"
            width="36"
            height="14"
            patternUnits="userSpaceOnUse"
          >
            <rect width="36" height="14" fill="#ebe0ce" />
            <path
              d="M0 7 H36 M18 0 V7 M0 7 V14"
              fill="none"
              stroke="#dcccb4"
              strokeWidth="0.9"
            />
          </pattern>
          {/* Soft carpet for Lounge */}
          <pattern
            id="loungeRug"
            width="12"
            height="12"
            patternUnits="userSpaceOnUse"
          >
            <rect width="12" height="12" fill="#dde5e0" />
            <circle cx="6" cy="6" r="1" fill="#cdd8d1" />
          </pattern>
        </defs>

        {/* Outer Architectural Building Shell */}
        <rect
          x="4"
          y="4"
          width="952"
          height="344"
          rx="14"
          fill="#354052"
        />
        <rect
          x="12"
          y="12"
          width="936"
          height="328"
          rx="9"
          fill="url(#brightTiles)"
        />

        {/* Top Daylight Glass Windows along North Wall */}
        {[60, 290, 480, 680, 845].map((wx, i) => (
          <g key={i}>
            <rect x={wx} y="6" width="76" height="7" rx="2" fill="#9bc7e6" />
            <rect x={wx + 4} y="8" width="68" height="2" fill="#d7eefc" />
          </g>
        ))}

        {/* === ROOM 1: EXECUTIVE SUITE (LEAD) === */}
        <rect x="14" y="14" width="218" height="176" rx="4" fill="url(#oakFloor)" />
        {/* Executive Persian-style warm rug */}
        <rect
          x="42"
          y="64"
          width="148"
          height="98"
          rx="5"
          fill="#d7c2a3"
          stroke="#b89b72"
          strokeWidth="1.5"
        />
        <rect
          x="48"
          y="70"
          width="136"
          height="86"
          rx="3"
          fill="none"
          stroke="#c8ad84"
          strokeWidth="1"
          strokeDasharray="4 3"
        />
        {/* Executive Bookshelf & Whiteboard on North Wall */}
        <rect x="24" y="18" width="58" height="16" rx="2" fill="#7c5d41" stroke="#4d3826" strokeWidth="1" />
        <rect x="28" y="21" width="8" height="10" fill="#4f7cac" />
        <rect x="38" y="21" width="7" height="10" fill="#c78636" />
        <rect x="47" y="21" width="9" height="10" fill="#2f8f72" />
        <rect x="58" y="21" width="8" height="10" fill="#b35f78" />
        <rect x="68" y="21" width="10" height="10" fill="#d7c2a3" />
        {/* Whiteboard */}
        <rect x="108" y="17" width="86" height="14" rx="2" fill="#ffffff" stroke="#8a97aa" strokeWidth="1.2" />
        <line x1="116" y1="22" x2="152" y2="22" stroke="#4f7cac" strokeWidth="1.6" />
        <line x1="116" y1="26" x2="176" y2="26" stroke="#c78636" strokeWidth="1.4" />
        {/* Glass Partition Walls with sliding doorway at y=156..190 */}
        <rect x="230" y="12" width="6" height="140" fill="#46546a" />
        <rect x="231.5" y="28" width="3" height="108" fill="#a8d0eb" />
        <rect x="12" y="188" width="194" height="6" fill="#46546a" />
        <rect x="34" y="189.5" width="144" height="3" fill="#a8d0eb" />
        <text x="24" y="48" className="roomTagLight">
          EXECUTIVE · LEAD
        </text>

        {/* === ROOM 2: ENGINEERING & STUDIO FLOOR === */}
        {/* Wall Whiteboards & Sticky Notes */}
        <rect x="292" y="16" width="84" height="14" rx="2" fill="#ffffff" stroke="#8a97aa" strokeWidth="1.2" />
        <rect x="298" y="19" width="10" height="7" fill="#f7d774" />
        <rect x="311" y="19" width="10" height="7" fill="#9bd5c2" />
        <rect x="324" y="19" width="10" height="7" fill="#f3b6c6" />
        <line x1="340" y1="23" x2="368" y2="23" stroke="#64748b" strokeWidth="1.5" />

        {/* Server Rack Towers next to Quality Gates */}
        <g transform="translate(778, 18)">
          <rect x="0" y="0" width="28" height="44" rx="3" fill="#2c3547" stroke="#1b2230" strokeWidth="1.2" />
          <rect x="4" y="5" width="20" height="7" rx="1" fill="#1e2533" />
          <circle cx="8" cy="8.5" r="1.6" fill="#34d399" className="ledBlink" />
          <circle cx="13" cy="8.5" r="1.6" fill="#60a5fa" />
          <rect x="4" y="16" width="20" height="7" rx="1" fill="#1e2533" />
          <circle cx="8" cy="19.5" r="1.6" fill="#34d399" />
          <circle cx="13" cy="19.5" r="1.6" fill="#fbbf24" className="ledBlink" />
          <rect x="4" y="27" width="20" height="11" rx="1" fill="#1e2533" />
          <line x1="7" y1="31" x2="21" y2="31" stroke="#475569" strokeWidth="1.2" />
          <line x1="7" y1="35" x2="21" y2="35" stroke="#475569" strokeWidth="1.2" />
        </g>

        {/* Subtle divider between Engineering & QA Wing */}
        <rect x="812" y="12" width="5" height="92" fill="#64748b" opacity="0.55" />
        <text x="248" y="45" className="roomTagLight">
          ENGINEERING STUDIO
        </text>
        <text x="826" y="45" className="roomTagLight">
          QA LAB
        </text>

        {/* === CENTRAL HALLWAY & BRIEFING STATUS HUB === */}
        <rect x="16" y="196" width="928" height="36" fill="#dce4ee" opacity="0.7" />
        {/* Briefing Table / Status Kiosk in center hallway island */}
        <g transform="translate(466, 200)">
          <rect x="-56" y="3" width="112" height="22" rx="11" fill="#ffffff" stroke="#b9c6d6" strokeWidth="1.3" />
          <circle cx="-42" cy="14" r="3.5" fill={activeNonLead || leadActive ? "#1f9d6c" : "#94a3b8"} />
          <text x="6" y="17.5" textAnchor="middle" className="hubTag">
            {hubStatus}
          </text>
        </g>

        {/* === BOTTOM WING: SPARE HOT-DESKS, LOUNGE, COFFEE BAR & DEVICE BENCH === */}
        {/* Bottom-Left: Spare Collab Hot-Desks (extra life & realism!) */}
        <rect x="18" y="240" width="194" height="92" rx="6" fill="#e2e8f0" stroke="#cbd5e1" strokeWidth="1" />
        <text x="28" y="255" className="roomTagLight">
          COLLAB DESKS
        </text>
        {[66, 158].map((dx, i) => (
          <g key={i} transform={`translate(${dx}, 296)`}>
            <rect x="-12" y="-26" width="24" height="12" rx="4" fill="#94a3b8" />
            <rect x="-34" y="-12" width="68" height="24" rx="4" fill="#d9c3a3" stroke="#a68a64" strokeWidth="1.1" />
            <rect x="-15" y="-6" width="24" height="12" rx="2" fill="#253042" />
            <rect x="-13" y="-4" width="20" height="8" rx="1" fill="#60a5fa" opacity="0.45" />
            <circle cx="20" cy="0" r="3.5" fill="#ffffff" stroke="#94a3b8" strokeWidth="1" />
          </g>
        ))}

        {/* Bottom-Center: Cozy Lounge + Coffee Bar + Water Cooler */}
        <rect x="224" y="240" width="538" height="92" rx="6" fill="url(#loungeRug)" stroke="#c5d2cb" strokeWidth="1.2" />
        <text x="238" y="255" className="roomTagLight">
          LOUNGE &amp; COFFEE BAR
        </text>

        {/* Plush L-Sofa */}
        <rect x="242" y="294" width="112" height="26" rx="7" fill="#5b7388" stroke="#3b4d5e" strokeWidth="1.2" />
        <rect x="248" y="308" width="100" height="10" rx="4" fill="#465b6e" />
        <rect x="252" y="298" width="28" height="9" rx="3" fill="#738da3" />
        <rect x="284" y="298" width="28" height="9" rx="3" fill="#738da3" />
        <rect x="316" y="298" width="28" height="9" rx="3" fill="#738da3" />

        {/* Coffee Table with open notebook & cups */}
        <rect x="378" y="296" width="66" height="24" rx="5" fill="#d6be9c" stroke="#9c805b" strokeWidth="1.2" />
        <rect x="386" y="301" width="16" height="12" rx="1.5" fill="#ffffff" stroke="#cbd5e1" strokeWidth="0.8" />
        <circle cx="416" cy="306" r="4" fill="#ffffff" stroke="#b9834c" strokeWidth="1.2" />
        <circle cx="430" cy="310" r="3.5" fill="#2f8f72" />

        {/* Espresso Bar Counter with animated coffee steam */}
        <rect x="492" y="292" width="118" height="28" rx="4" fill="#caa882" stroke="#8c6d4a" strokeWidth="1.2" />
        <rect x="504" y="297" width="26" height="16" rx="2" fill="#2c3547" />
        <circle cx="511" cy="304" r="2.2" fill="#34d399" />
        <circle cx="521" cy="304" r="2.2" fill="#f59e0b" />
        {/* Rising coffee steam */}
        <path
          d="M542 299 Q545 294 542 289"
          fill="none"
          stroke="#94a3b8"
          strokeWidth="1.3"
          strokeLinecap="round"
          className="coffeeSteam"
        />
        <path
          d="M548 299 Q551 293 548 288"
          fill="none"
          stroke="#94a3b8"
          strokeWidth="1.3"
          strokeLinecap="round"
          className="coffeeSteam"
        />
        <circle cx="545" cy="305" r="4.5" fill="#ffffff" stroke="#8c6d4a" strokeWidth="1" />
        {/* Snack tray */}
        <rect x="568" y="298" width="28" height="14" rx="3" fill="#f8fafc" stroke="#cbd5e1" strokeWidth="1" />
        <circle cx="576" cy="305" r="3" fill="#d97757" />
        <circle cx="586" cy="305" r="3" fill="#eab308" />

        {/* Water Cooler */}
        <g transform="translate(692, 296)">
          <rect x="-10" y="-12" width="20" height="24" rx="4" fill="#f8fafc" stroke="#94a3b8" strokeWidth="1.2" />
          <circle cx="0" cy="-2" r="6" fill="#7dd3fc" stroke="#38bdf8" strokeWidth="1" />
          <circle cx="-3" cy="8" r="1.6" fill="#ef4444" />
          <circle cx="3" cy="8" r="1.6" fill="#3b82f6" />
        </g>

        {/* Bottom-Right: Mobile Device Lab */}
        <rect x="774" y="240" width="168" height="92" rx="6" fill="#e1eaf0" stroke="#bfcfd9" strokeWidth="1.2" />
        <text x="784" y="255" className="roomTagLight">
          DEVICE LAB
        </text>
        {/* Test Bench phones when Tester not rendered */}
        {!roles.some((r) => r.role === "tester") && (
          <g transform="translate(856, 292)">
            <rect x="-44" y="-14" width="88" height="28" rx="5" fill="#d9c3a3" stroke="#a68a64" strokeWidth="1.1" />
            <rect x="-24" y="-8" width="10" height="16" rx="2" fill="#1e293b" />
            <rect x="-22" y="-6" width="6" height="12" fill="#38bdf8" opacity="0.7" />
            <rect x="-4" y="-8" width="10" height="16" rx="2" fill="#1e293b" />
            <rect x="-2" y="-6" width="6" height="12" fill="#34d399" opacity="0.7" />
            <rect x="16" y="-9" width="14" height="18" rx="2" fill="#1e293b" />
          </g>
        )}

        {/* Lush Potted Office Plants */}
        {[
          [30, 172],
          [214, 172],
          [252, 168],
          [928, 34],
          [238, 322],
          [746, 322],
        ].map(([px, py], i) => (
          <g key={i} transform={`translate(${px}, ${py})`}>
            <circle cx="0" cy="0" r="10" fill="#c59c72" stroke="#856343" strokeWidth="1.1" />
            <circle cx="-3" cy="-2" r="5.5" fill="#2f7d5e" />
            <circle cx="3.5" cy="1" r="5" fill="#3f9a75" />
            <circle cx="0" cy="-4.5" r="4" fill="#59b890" />
          </g>
        ))}

        {/* === WORKSTATIONS (Clickable!) === */}
        {visibleStations.map(({ role, st }) => {
          const isSelected = activeChannel === role.role;
          const isWaiting = role.role === "planner" && waitingPlanner;
          const phoneLifted =
            callConnected && (role.role === "lead" || role.role === callTarget);
          const isLead = role.role === "lead";
          const isBottom = role.role === "tester";

          return (
            <g
              key={role.role}
              className="stationGroup"
              onClick={() => onPick(role.role)}
              style={{ cursor: "pointer" }}
            >
              {/* Ergonomic Office Chair */}
              <rect
                x={st.seat.x - 14}
                y={st.seat.y - (isBottom ? 4 : 11)}
                width="28"
                height="16"
                rx="6"
                fill="#526075"
                stroke="#333e50"
                strokeWidth="1.1"
              />

              {/* Desk Top (rich oak for Lead, clean light-birch for team) */}
              <rect
                x={st.desk.x - 52}
                y={st.desk.y - 18}
                width="104"
                height="36"
                rx="6"
                fill={isLead ? "#c9a477" : "#e3d1b7"}
                stroke={
                  role.active
                    ? "#1f9d6c"
                    : isSelected
                      ? "#9c7036"
                      : isWaiting
                        ? "#d98218"
                        : "#9e8565"
                }
                strokeWidth={role.active || isSelected ? "2.4" : "1.3"}
              />
              {/* Subtle desk front edge shadow */}
              <rect
                x={st.desk.x - 51}
                y={st.desk.y + 13}
                width="102"
                height="4"
                rx="2"
                fill="#000"
                opacity="0.1"
              />

              {/* Dual / Wide Computer Monitors */}
              <rect
                x={st.desk.x - 36}
                y={st.desk.y - 11}
                width="26"
                height="18"
                rx="2.5"
                fill="#1f2735"
                stroke="#3a4659"
                strokeWidth="1"
              />
              <rect
                x={st.desk.x - 6}
                y={st.desk.y - 11}
                width="28"
                height="18"
                rx="2.5"
                fill="#1f2735"
                stroke="#3a4659"
                strokeWidth="1"
              />
              {/* Screen glows & live code bars */}
              <rect
                x={st.desk.x - 33.5}
                y={st.desk.y - 8.5}
                width="21"
                height="13"
                rx="1.2"
                fill={role.active ? "#197c60" : "#34465e"}
                className={role.active ? "monitorActive" : ""}
              />
              <rect
                x={st.desk.x - 3.5}
                y={st.desk.y - 8.5}
                width="23"
                height="13"
                rx="1.2"
                fill={role.active ? "#2a699c" : "#2f3f56"}
                className={role.active ? "monitorActive" : ""}
              />
              {/* Tiny code/chart lines on screens */}
              <g stroke="#e2f1ff" strokeWidth="1.2" opacity={role.active ? 0.92 : 0.4}>
                <line x1={st.desk.x - 31} y1={st.desk.y - 4} x2={st.desk.x - 16} y2={st.desk.y - 4} />
                <line x1={st.desk.x - 31} y1={st.desk.y} x2={st.desk.x - 20} y2={st.desk.y} />
                <line x1={st.desk.x - 1} y1={st.desk.y - 4} x2={st.desk.x + 15} y2={st.desk.y - 4} />
                <line x1={st.desk.x - 1} y1={st.desk.y} x2={st.desk.x + 11} y2={st.desk.y} />
              </g>

              {/* Coffee Mug on desk */}
              <circle
                cx={st.desk.x - 43}
                cy={st.desk.y + 4}
                r="3.8"
                fill="#ffffff"
                stroke="#94a3b8"
                strokeWidth="1"
              />
              <circle cx={st.desk.x - 43} cy={st.desk.y + 4} r="2" fill="#7c5032" />

              {/* Desk Phone Base */}
              <rect
                x={st.phone.x - 12}
                y={st.phone.y - 6}
                width="16"
                height="11"
                rx="2.5"
                fill="#273040"
                stroke={phoneLifted ? "#d9922b" : "#4b586e"}
                strokeWidth="1.1"
              />
              {/* Phone Keypad dots */}
              <circle cx={st.phone.x - 6} cy={st.phone.y - 1} r="1" fill="#94a3b8" />
              <circle cx={st.phone.x - 2} cy={st.phone.y - 1} r="1" fill="#94a3b8" />
              {/* Handset on cradle (hidden when employee lifts it!) */}
              {!phoneLifted && (
                <rect
                  x={st.phone.x - 13}
                  y={st.phone.y - 9}
                  width="18"
                  height="4.2"
                  rx="2"
                  fill="#151922"
                />
              )}
              {phoneLifted && (
                <circle
                  cx={st.phone.x - 4}
                  cy={st.phone.y - 3}
                  r="2.4"
                  fill="#f59e0b"
                  className="phoneLed"
                />
              )}

              {/* Crisp Nameplate Pill below desk */}
              <rect
                x={st.desk.x - 42}
                y={st.desk.y + 22}
                width="84"
                height="24"
                rx="6"
                fill={isSelected ? "#2c3547" : "#ffffff"}
                stroke={isSelected ? "#c9a96e" : "#cbd5e1"}
                strokeWidth="1.1"
                opacity="0.96"
              />
              <text
                x={st.desk.x}
                y={st.desk.y + 33}
                textAnchor="middle"
                className={isSelected ? "deskNameSel" : "deskNameLight"}
              >
                {st.label}
              </text>
              <text
                x={st.desk.x}
                y={st.desk.y + 43}
                textAnchor="middle"
                className={isSelected ? "deskMetaSel" : "deskMetaLight"}
              >
                {role.provider
                  ? [role.provider, role.profile].filter(Boolean).join(" · ")
                  : "local"}
              </text>
            </g>
          );
        })}

        {/* Animated Phone Call Arc + Flying Signal Envelope between Lead & Employee */}
        {callConnected && targetSt && (
          <g className="callLink" pointerEvents="none">
            <path
              d={`M ${leadSt.phone.x - 4} ${leadSt.phone.y - 6} Q ${(leadSt.phone.x + targetSt.phone.x) / 2} 14 ${targetSt.phone.x - 4} ${targetSt.phone.y - 6}`}
              fill="none"
              stroke="#c9882b"
              strokeWidth="2.4"
              strokeDasharray="6 5"
              className="callArc"
            />
            <circle r="4.5" fill="#d9922b" stroke="#ffffff" strokeWidth="1.2">
              <animateMotion
                dur="1.3s"
                repeatCount="indefinite"
                path={`M ${leadSt.phone.x - 4} ${leadSt.phone.y - 6} Q ${(leadSt.phone.x + targetSt.phone.x) / 2} 14 ${targetSt.phone.x - 4} ${targetSt.phone.y - 6}`}
              />
            </circle>
          </g>
        )}

        {/* === HUMAN EMPLOYEES === */}
        {visibleStations.map(({ role, st }) => {
          const m = motion[role.role] || {
            x: st.seat.x,
            y: st.seat.y,
            goal: "desk" as const,
            walking: false,
            step: 0,
            facing: (role.role === "tester" ? "up" : "down") as Facing,
            waypoints: [],
          };
          const onPhone =
            callConnected && (role.role === "lead" || role.role === callTarget);
          const isWaiting = role.role === "planner" && waitingPlanner;
          const isSelected = activeChannel === role.role;
          return (
            <g
              key={"emp-" + role.role}
              onClick={() => onPick(role.role)}
              style={{ cursor: "pointer" }}
            >
              <HumanSprite
                st={st}
                motion={m}
                active={role.active}
                onPhone={onPhone}
                waiting={isWaiting}
                selected={isSelected}
              />
            </g>
          );
        })}

        {/* Crisp Speech Bubbles */}
        {leadBubble && motion.lead && (
          <g
            transform={`translate(${motion.lead.x.toFixed(1)}, ${(motion.lead.y - 34).toFixed(1)})`}
            pointerEvents="none"
          >
            <rect
              x="-58"
              y="-15"
              width="116"
              height="21"
              rx="10"
              fill="#ffffff"
              stroke="#c9882b"
              strokeWidth="1.5"
            />
            <text x="0" y="-1.5" textAnchor="middle" className="bubbleTextLight">
              {leadBubble}
            </text>
          </g>
        )}
        {callConnected && targetBubble && targetSt && motion[callTarget] && (
          <g
            transform={`translate(${motion[callTarget].x.toFixed(1)}, ${(motion[callTarget].y - 34).toFixed(1)})`}
            pointerEvents="none"
          >
            <rect
              x="-58"
              y="-15"
              width="116"
              height="21"
              rx="10"
              fill="#ffffff"
              stroke="#1f9d6c"
              strokeWidth="1.5"
            />
            <text x="0" y="-1.5" textAnchor="middle" className="bubbleTextLight">
              {targetBubble}
            </text>
          </g>
        )}
      </svg>
    </div>
  );
}
