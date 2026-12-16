import { useEffect, useState } from "react";
import {
  Activity,
  Files,
  ChartNoAxesColumn,
  Stethoscope,
  X,
  RefreshCw,
} from "lucide-react";
import { api } from "./api";
import type { State, Log, Send } from "./types";
import { Breakdown } from "./Cards";
import { names } from "./Stage";

type Health = {
  lines: { ok: boolean | null; name: string; detail: string; fix: string }[];
  quotas: { label: string; remaining: number }[];
  cooldowns: string[];
};
type Diff = {
  patch: string;
  outside: string[];
  truncated: boolean;
  hidden: number;
};
const tabs = [
  ["Activity", Activity],
  ["Files", Files],
  ["Spend", ChartNoAxesColumn],
  ["Health", Stethoscope],
] as const;
function describe(log: Log) {
  return (
    log.line ||
    Object.entries(log)
      .filter(
        ([k, v]) => !["ts", "kind", "task", "role"].includes(k) && v != null,
      )
      .map(
        ([k, v]) => k + " " + (typeof v === "object" ? JSON.stringify(v) : v),
      )
      .join(" · ")
  );
}

export function Inspector({
  path,
  state,
  logs,
  focus,
  clear,
  send,
}: {
  path: string;
  state: State;
  logs: Log[];
  focus: string;
  clear: () => void;
  send: Send;
}) {
  const [tab, choose] = useState("Activity"),
    [diff, setDiff] = useState<Diff>(),
    [health, setHealth] = useState<Health>(),
    [error, fail] = useState("");
  const [refresh, reload] = useState(0);
  const t = state.task;
  useEffect(() => {
    if (focus) choose("Activity");
  }, [focus]);
  useEffect(() => {
    const c = new AbortController();
    fail("");
    if (tab === "Files" && t)
      api<Diff>(path + "/diff", undefined, { signal: c.signal })
        .then(setDiff)
        .catch((e) => !c.signal.aborted && fail(e.message));
    if (tab === "Health")
      api<Health>(path + "/doctor", undefined, { signal: c.signal })
        .then(setHealth)
        .catch((e) => !c.signal.aborted && fail(e.message));
    return () => c.abort();
  }, [tab, refresh, path, t?.updated_at]);
  const runs = state.spend.runs.filter((r) => !focus || r.role === focus);
  const filtered = logs.filter(
    (l) =>
      !focus ||
      l.role === focus ||
      (focus === "gates" && l.kind === "check") ||
      l.kind === "runner_log",
  );
  return (
    <aside className="inspector">
      <nav>
        {tabs.map(([label, Icon]) => (
          <button
            key={label}
            onClick={() => choose(label)}
            className={tab === label ? "chosen" : ""}
          >
            <Icon />
            {label}
          </button>
        ))}
      </nav>
      <div className="scroll">
        {focus && (
          <button className="chip" onClick={clear}>
            {names[focus]}
            <X />
          </button>
        )}
        {error && <p role="alert">{error}</p>}
        {tab === "Activity" && (
          <>
            {focus && (
              <>
                <h3>
                  {runs.reduce((n, r) => n + r.units, 0).toLocaleString()}{" "}
                  tokens
                </h3>
                {runs
                  .slice(-5)
                  .reverse()
                  .map((r, i) => (
                    <p key={i}>
                      {r.provider} {r.model} · {r.status} ·{" "}
                      {r.duration_s.toFixed(1)}s
                    </p>
                  ))}
              </>
            )}
            <h3>
              Live activity <small>{filtered.length}</small>
            </h3>
            {!filtered.length && (
              <p className="muted">
                Checks, decisions and runner output will appear here.
              </p>
            )}
            <ol className="feed">
              {filtered
                .slice()
                .reverse()
                .map((log, i) => (
                  <li key={i}>
                    <strong>{log.role || log.kind.replaceAll("_", " ")}</strong>
                    <time>
                      {log.ts &&
                        new Date(log.ts).toLocaleTimeString([], {
                          hour: "2-digit",
                          minute: "2-digit",
                        })}
                    </time>
                    <p dir="auto">{describe(log)}</p>
                  </li>
                ))}
            </ol>
          </>
        )}
        {tab === "Files" && (
          <>
            <h3>
              Working changes
              <button
                aria-label="Refresh diff"
                onClick={() => reload((n) => n + 1)}
              >
                <RefreshCw />
              </button>
            </h3>
            {!t ? (
              <p>No active task.</p>
            ) : (
              <>
                {[
                  ["Agent", t.agent_files],
                  ["Your edits", t.user_files],
                  ["Outside task", diff?.outside || []],
                ].map(([label, paths]) => (
                  <div key={String(label)}>
                    <h4>{label}</h4>
                    {(paths as string[]).map((f) => (
                      <code key={f} dir="ltr">
                        {f}
                      </code>
                    ))}
                  </div>
                ))}
                {diff && (
                  <>
                    <p>
                      {diff.hidden
                        ? diff.hidden + " private files hidden. "
                        : ""}
                      {diff.truncated ? "Patch truncated." : ""}
                    </p>
                    <pre dir="ltr" className="patch">
                      {diff.patch.split("\n").map((line, i) => (
                        <div
                          key={i}
                          className={
                            line.startsWith("+")
                              ? "added"
                              : line.startsWith("-")
                                ? "deleted"
                                : ""
                          }
                        >
                          {line}
                        </div>
                      ))}
                    </pre>
                  </>
                )}
              </>
            )}
          </>
        )}
        {tab === "Spend" && (
          <>
            <h3>{t ? "Task spend" : "Project spend"}</h3>
            {runs.length ? (
              <Breakdown spend={{ ...state.spend, runs }} />
            ) : (
              <p>No recorded runs.</p>
            )}
            <h4>Finished tasks</h4>
            {state.spend.history
              .slice()
              .reverse()
              .map((m, i) => (
                <p key={i}>
                  {m.task} · {m.state}
                  <small>
                    {m.units?.toLocaleString()} tokens · {m.minutes} min
                  </small>
                </p>
              ))}
          </>
        )}
        {tab === "Health" && (
          <>
            <h3>
              Doctor
              <button
                aria-label="Refresh doctor"
                onClick={() => {
                  setHealth(undefined);
                  reload((n) => n + 1);
                }}
              >
                <RefreshCw />
              </button>
            </h3>
            {!health && !error && <p>Checking installed tools…</p>}
            {health?.cooldowns.map((key) => (
              <button
                key={key}
                onClick={async () => {
                  if (await send("cooldown", { key })) reload((n) => n + 1);
                }}
              >
                Reset cooldown · {key}
              </button>
            ))}
            {health?.quotas.map((q, i) => (
              <label key={i}>
                {q.label} · {Math.round(q.remaining * 100)}% left
                <progress max="1" value={q.remaining} />
              </label>
            ))}
            {health?.lines.map((line, i) => (
              <p key={i}>
                <span className={line.ok ? "green" : "amber"}>
                  {line.ok ? "✓" : line.ok === false ? "×" : "!"}
                </span>{" "}
                {line.name}
                <small dir="auto">{line.detail}</small>
                {line.fix && <small>{line.fix}</small>}
              </p>
            ))}
          </>
        )}
      </div>
    </aside>
  );
}
