import { useState, useEffect, useRef, useCallback } from "react";
import { createRoot } from "react-dom/client";
import {
  Plus,
  PanelLeft,
  PanelRight,
  ArrowUp,
  Moon,
  Sun,
  Languages,
  FolderGit2,
  Cable,
  ShieldCheck,
  Layers3,
  ChevronRight,
  MessageSquareText,
  Trash2,
  GitBranch,
  SquareKanban,
  X,
} from "lucide-react";
import "@fontsource-variable/geist/index.css";
import "./style.css";
import { connect, api, events, native, notify, confirmAction } from "./api";
import type { Hub, Log, Project, State, Send } from "./types";
import { Bot, Stage, names as roleNames } from "./Stage";
import { TaskCard, GuardCard } from "./Cards";
import { Setup, Connections, Add } from "./Connections";
import { Inspector } from "./Inspector";
import { VoiceControls } from "./Voice";
import { Board } from "./Board";

function AgentChannel({
  role,
  state,
  logs,
  path,
  send,
  onBack,
}: {
  role: string;
  state: State;
  logs: Log[];
  path: string;
  send: Send;
  onBack: () => void;
}) {
  const task = state.task;
  const info = state.roles.find((r) => r.role === role);
  const runs = state.spend.runs.filter((r) => r.role === role);
  const totalTokens = runs.reduce((n, r) => n + r.units, 0);
  const roleLogs = logs.filter(
    (l) =>
      l.role === role ||
      (role === "gates" && l.kind === "check") ||
      (info?.active && l.kind === "runner_log"),
  );
  const handoffs = (task?.timeline || []).filter(
    (h) => h.frm === role || h.to === role || h.role === role,
  );
  const active = Boolean(info?.active);

  return (
    <>
      <div className="scroll thread">
        <div className="channelBanner">
          <div>
            <strong>{roleNames[role] || role}</strong>
            <small dir="ltr">
              {[info?.provider, info?.profile, info?.model]
                .filter(Boolean)
                .join(" / ") || "Local · 0 tokens"}
              {runs.length > 0 &&
                ` · ${totalTokens.toLocaleString()} tokens (${runs.length} run${runs.length > 1 ? "s" : ""})`}
            </small>
          </div>
          <span className={"statusPill " + (active ? "live" : "")}>
            {active ? "Working now…" : "Standby"}
          </span>
        </div>

        {!task ? (
          <div className="welcome channelEmpty">
            <Bot role={role} />
            <h2>{roleNames[role] || role} is standing by</h2>
            <p>
              Start a task in Lead chat and you will see every handoff, live
              step, and output for {roleNames[role] || role} right here.
            </p>
            <button className="primary" onClick={onBack}>
              Back to Lead chat
            </button>
          </div>
        ) : (
          <>
            {/* Handoff brief from Lead */}
            <div className="handoffCard">
              <b>Lead → {roleNames[role] || role}</b>
              <p dir="auto">
                {task.title}
                {task.request ? ` — ${task.request}` : ""}
              </p>
            </div>

            {/* Role-specific structured work */}
            {role === "planner" && (
              <>
                {task.questions.length > 0 && (
                  <div className="message">
                    <b>Planner · Questions</b>
                    {task.questions.map((q, i) => (
                      <p dir="auto" key={i}>
                        {i + 1}. {q}
                      </p>
                    ))}
                  </div>
                )}
                {task.plan && (
                  <div className="message">
                    <b>Planner · Plan v{task.counters.plan_version}</b>
                    {task.plan.steps.map((s) => (
                      <p dir="auto" key={s.n}>
                        {s.n}. {s.text}
                      </p>
                    ))}
                  </div>
                )}
                {(task.state === "plan_ready" ||
                  task.state === "awaiting_answers") && (
                  <TaskCard
                    key={task.id + task.state + task.counters.plan_version}
                    task={task}
                    path={path}
                    spend={state.spend}
                    send={send}
                    working={state.working}
                  />
                )}
              </>
            )}

            {role === "implementer" && (
              <>
                {task.plan && (
                  <div className="message">
                    <b>Approved steps received</b>
                    {task.plan.steps.map((s) => (
                      <p dir="auto" key={s.n}>
                        {s.n}. {s.text}
                      </p>
                    ))}
                  </div>
                )}
                {(task.implementer_runs || []).map((run, idx) => (
                  <div className="message" key={idx}>
                    <b>
                      Implementer · Turn {idx + 1} ({run.status || "done"})
                    </b>
                    <p dir="auto">{run.summary}</p>
                    {run.files_changed.length > 0 && (
                      <code dir="ltr">{run.files_changed.join("\n")}</code>
                    )}
                    {run.could_not.length > 0 && (
                      <p className="amber" dir="auto">
                        Could not: {run.could_not.join("; ")}
                      </p>
                    )}
                  </div>
                ))}
                {active && (
                  <div className="message">
                    <b>Implementer</b>
                    <p>Editing project files…</p>
                  </div>
                )}
              </>
            )}

            {role === "gates" && (
              <div className="message">
                <b>Quality gates (0 tokens)</b>
                <p>
                  Status: {task.checks?.status || (active ? "Running…" : "Pending")}
                </p>
                {task.checks?.notes?.map((n, i) => (
                  <p key={i} dir="auto">
                    • {n}
                  </p>
                ))}
                {task.findings.map((f, i) => (
                  <p key={i} dir="auto">
                    <bdi>
                      [{f.severity}] {f.file} {f.line}
                    </bdi>{" "}
                    {f.message || f.problem}
                  </p>
                ))}
              </div>
            )}

            {role === "qa" && (
              <div className="message">
                <b>QA reviewer</b>
                {task.qa ? (
                  <>
                    <p dir="auto">
                      Verdict: {task.qa.verdict} — {task.qa.summary}
                    </p>
                    {task.qa.findings.map((f, i) => (
                      <p key={i} dir="auto">
                        <bdi>
                          [{f.severity}] {f.file}:{f.line}
                        </bdi>{" "}
                        {f.problem || f.message}
                      </p>
                    ))}
                  </>
                ) : (
                  <p>
                    {active
                      ? "Reviewing the diff and acceptance criteria…"
                      : "Waiting for checks to pass before QA."}
                  </p>
                )}
              </div>
            )}

            {role === "tester" && (
              <div className="message">
                <b>Device tester</b>
                <p dir="auto">
                  {task.device
                    ? `${task.device.status}: ${task.device.summary}`
                    : active
                      ? "Running the app on the connected device…"
                      : "No device test run on this task yet."}
                </p>
              </div>
            )}

            {/* Handoff events touching this agent */}
            {handoffs.map((h, i) => (
              <div className="handoffCard" key={i}>
                <b>{h.title}</b>
                <p dir="auto">{h.body}</p>
              </div>
            ))}

            {/* Live streaming logs for this agent */}
            {roleLogs.length > 0 && (
              <div className="channelLogs">
                <h4>Live activity</h4>
                {roleLogs.slice(-12).map((l, i) => (
                  <pre key={i} dir="auto">
                    {l.line ||
                      Object.entries(l)
                        .filter(
                          ([k, v]) =>
                            !["ts", "kind", "task", "role"].includes(k) &&
                            v != null,
                        )
                        .map(([k, v]) => `${k}: ${String(v)}`)
                        .join(" · ")}
                  </pre>
                ))}
              </div>
            )}
          </>
        )}
      </div>

      <div className="channelFooter">
        <small>
          Watching {roleNames[role] || role} live · switch to Lead to send new
          requests
        </small>
        <button className="primary ms-auto" onClick={onBack}>
          Back to Lead
        </button>
      </div>
    </>
  );
}

function Lead({
  state,
  logs,
  channel,
  onChannel,
  path,
  send,
}: {
  state: State;
  logs: Log[];
  channel: string;
  onChannel: (role: string) => void;
  path: string;
  send: Send;
}) {
  const [text, write] = useState("");
  const list = useRef<HTMLDivElement>(null);
  const task = state.task;
  const form = useRef<HTMLFormElement>(null);
  const provider = state.roles[0];
  useEffect(() => {
    if (channel !== "lead") return;
    const box = list.current;
    if (!box) return;
    const first = box.querySelector<HTMLElement>(".decision");
    if (first && !state.busy)
      box.scrollTop +=
        first.getBoundingClientRect().top -
        box.getBoundingClientRect().top -
        16;
    else box.scrollTop = box.scrollHeight;
  }, [
    channel,
    state.messages.length,
    state.partial,
    state.busy,
    task?.state,
    task?.timeline?.length,
    task?.counters.plan_version,
    state.approvals.length,
  ]);
  const handoffs = task?.timeline || [];
  return (
    <section className="conversation">
      <header className="chatHeader">
        <div className="channelTabs" role="tablist" aria-label="Agent chats">
          {state.roles.map((r) => {
            const active = channel === r.role;
            return (
              <button
                key={r.role}
                role="tab"
                aria-selected={active}
                className={"channelTab " + (active ? "active" : "")}
                onClick={() => onChannel(r.role)}
              >
                {r.role === "lead" && <MessageSquareText size={14} />}
                <span>{roleNames[r.role] || r.role}</span>
                {r.active && <i className="liveDot" title="Working now" />}
              </button>
            );
          })}
        </div>
        <small className="ms-auto">
          {channel === "lead"
            ? state.busy
              ? "Responding…"
              : `${provider.provider}${provider.profile ? " · " + provider.profile : ""}`
            : task?.state.replaceAll("_", " ") || "Standby"}
        </small>
      </header>
      {channel !== "lead" ? (
        <AgentChannel
          role={channel}
          state={state}
          logs={logs}
          path={path}
          send={send}
          onBack={() => onChannel("lead")}
        />
      ) : (
        <>
          <div className="scroll thread" ref={list}>
            {!state.messages.length && !task && !state.approvals.length && (
              <div className="welcome">
                <Bot role="lead" />
                <h2>What are we working on?</h2>
                <p>
                  Give your Lead a task or ask a question about this project.
                </p>
                <div className="flex flex-wrap justify-center gap-2">
                  {[
                    "Explain the architecture",
                    "Plan a change",
                    "Review my diff",
                  ].map((s) => (
                    <button
                      key={s}
                      onClick={() => {
                        write(s + " ");
                        form.current?.querySelector("textarea")?.focus();
                      }}
                    >
                      {s}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {state.messages.map((m, i) => (
              <div key={i} className={"message " + m.role}>
                <b>{m.role === "lead" ? "Lead" : "You"}</b>
                <p dir="auto">{m.text}</p>
              </div>
            ))}
            {handoffs.length > 0 && (
              <div className="handoffStream" aria-label="Team activity">
                {handoffs.map((h, i) => (
                  <div className="handoffCard" key={i}>
                    <div className="handoffTop">
                      <b>{h.title}</b>
                      {h.role !== "lead" && (
                        <button
                          type="button"
                          className="handoffLink"
                          onClick={() => onChannel(h.role)}
                        >
                          Open {roleNames[h.role] || h.role} →
                        </button>
                      )}
                    </div>
                    <p dir="auto">{h.body}</p>
                  </div>
                ))}
              </div>
            )}
            {state.busy && (
              <div className="message">
                <b>Lead</b>
                <p aria-live="polite" dir="auto">
                  {state.partial || "Thinking…"}
                </p>
              </div>
            )}
            {state.approvals.map((a) => (
              <GuardCard key={a.id} approval={a} send={send} />
            ))}
            {task && (
              <TaskCard
                key={task.id + task.state + task.counters.plan_version}
                task={task}
                path={path}
                spend={state.spend}
                send={send}
                working={state.working}
              />
            )}
          </div>
          <form
            className="composer"
            ref={form}
            onSubmit={async (e) => {
              e.preventDefault();
              if (text.trim() && !state.busy && (await send("chat", { text })))
                write("");
            }}
          >
            <textarea
              aria-label="Message Lead"
              placeholder="Message your Lead…"
              rows={2}
              dir="auto"
              value={text}
              onChange={(e) => write(e.target.value)}
              onKeyDown={(e) => {
                if (
                  e.key === "Enter" &&
                  !e.shiftKey &&
                  !e.nativeEvent.isComposing
                ) {
                  e.preventDefault();
                  form.current?.requestSubmit();
                }
              }}
            />
            <div className="flex items-center gap-2">
              <ShieldCheck />
              <small>Lead runs require Guard</small>
              <div className="ms-auto flex items-center gap-2">
                <VoiceControls
                  disabled={state.busy}
                  onText={(spoken) => {
                    write((prev) => (prev.trim() ? `${prev.trim()} ${spoken}` : spoken));
                    form.current?.querySelector("textarea")?.focus();
                  }}
                />
                <button
                  aria-label="Send message"
                  disabled={!text.trim() || state.busy}
                  className="primary"
                >
                  <ArrowUp />
                </button>
              </div>
            </div>
          </form>
        </>
      )}
    </section>
  );
}

type OfficeProps = {
  projects: Project[];
  project?: Project;
  update: () => Promise<void>;
  select: (p: Project) => void;
  add: () => void;
};
function Office({ projects, project, update, select, add }: OfficeProps) {
  const path = "/" + project?.id;
  const [state, set] = useState<State>(),
    [hub, settings] = useState<Hub>(),
    [logs, log] = useState<Log[]>([]);
  const [focus, inspect] = useState(""),
    [channel, setChannel] = useState("lead"),
    [modal, show] = useState(false),
    [live, online] = useState(false);
  const [view, setView] = useState<"office" | "board">(
      localStorage.view === "board" ? "board" : "office",
    ),
    [boardVersion, boardChanged] = useState(0);
  const [committed, setCommitted] = useState("");
  const [notice, say] = useState(""),
    [waiting, wait] = useState(false),
    [panel, toggle] = useState("");
  const [dark, theme] = useState(
      localStorage.theme ? localStorage.theme === "dark" : true,
    ),
    [rtl, dir] = useState(localStorage.direction === "rtl");
  const prev = useRef<State | null>(null),
    sequence = useRef(0);
  const configured = project?.configured;
  const refresh = useCallback(async () => {
    if (!configured) return;
    const turn = ++sequence.current;
    try {
      const current = await api<State>(path + "/state");
      if (turn !== sequence.current) return;
      const last = prev.current,
        status = current.task?.state;
      if (last && project) {
        const reason = current.approvals.some(
          (a) => !last.approvals.some((old) => old.created_at === a.created_at),
        )
          ? "Guard approval requested"
          : status !== last.task?.state &&
              [
                "plan_ready",
                "blocked",
                "review_ready",
                "awaiting_answers",
              ].includes(status || "")
            ? status?.replaceAll("_", " ")
            : last.task?.state === "qa" && status !== "qa"
              ? "QA finished"
              : "";
        if (reason)
          void notify(project.name, reason).catch(() =>
            say("Notifications unavailable."),
          );
      }
      prev.current = current;
      set(current);
    } catch (e) {
      say(String(e));
    }
  }, [path, configured]);
  const loadHub = useCallback(async () => {
    if (configured)
      try {
        settings(await api<Hub>(path + "/connections"));
      } catch (e) {
        say(String(e));
      }
  }, [path, configured]);
  useEffect(() => {
    if (!configured) return;
    const c = new AbortController();
    void refresh();
    void loadHub();
    let timer = 0;
    void events(
      path,
      c.signal,
      (kind, data) => {
        if (kind === "runner_log" || kind === "debug_event") {
          if (kind === "runner_log" && !data.line?.trim()) return;
          log((prev) => {
            const next = { kind, ...data };
            const last = prev.at(-1);
            if (
              last?.kind === "runner_log" &&
              kind === "runner_log" &&
              (last.line || "").length < 700
            )
              return [
                ...prev.slice(0, -1),
                { kind, line: last.line + "\n" + data.line },
              ];
            return [...prev, next].slice(-300);
          });
        } else if (kind === "chat_delta" && data.text)
          set((prev) => prev && { ...prev, busy: true, partial: data.text });
        else if (kind === "board") boardChanged((n) => n + 1);
        else {
          clearTimeout(timer);
          timer = window.setTimeout(() => {
            void refresh();
            void update();
          }, 100);
        }
      },
      online,
    );
    return () => {
      c.abort();
      clearTimeout(timer);
      sequence.current++;
    };
  }, [path, refresh, configured, loadHub, update]);
  const send: Send = async (route, data) => {
    if (waiting) return false;
    wait(true);
    say("");
    try {
      const result = await api<{ message?: string; head?: string }>(
        path + "/" + route,
        data,
      );
      setCommitted(result.head || "");
      if (result.message) say(result.message.split("Next: mobile-harness")[0]);
      await Promise.all([
        update(),
        refresh(),
        ["add", "switch", "cooldown"].includes(route) ? loadHub() : null,
      ]);
      return true;
    } catch (e) {
      say(String(e));
      void refresh();
      return false;
    } finally {
      wait(false);
    }
  };
  function open(next: "office" | "board") {
    setView(next);
    localStorage.view = next;
  }
  const onBoard = view === "board" && Boolean(configured && state);
  function screen(name: string) {
    toggle(panel === name ? "" : name);
  }
  useEffect(() => {
    document.documentElement.dir = rtl ? "rtl" : "ltr";
    localStorage.direction = document.documentElement.dir;
    document.documentElement.dataset.theme = localStorage.theme = dark
      ? "dark"
      : "light";
  }, [rtl, dark]);
  return (
    <div className={"app " + panel + (onBoard ? " boardView" : "")}>
      <div className="top">
        <div className="brand">
          <span className="logo">
            <Layers3 />
          </span>
          Mobile Harness
        </div>
        <button aria-label="Projects" onClick={() => screen("left")}>
          <PanelLeft />
        </button>
        <h3 className="truncate" dir="auto">
          {project?.name || "Office"}
        </h3>
        {project && (
          <span className="projectStatus">
            <i data-status={project.status} />
            {project.status}
          </span>
        )}
        {state && (
          <div className="viewSwitch" role="tablist" aria-label="Project view">
            <button
              role="tab"
              aria-selected={!onBoard}
              className={onBoard ? "" : "chosen"}
              onClick={() => open("office")}
            >
              <MessageSquareText />
              <span>Office</span>
            </button>
            <button
              role="tab"
              aria-selected={onBoard}
              className={onBoard ? "chosen" : ""}
              onClick={() => open("board")}
            >
              <SquareKanban />
              <span>Board</span>
            </button>
          </div>
        )}
        <span className="connection ms-auto">
          <i data-status={live ? "Working" : "Idle"} />
          {live ? "Live" : "Local"}
        </span>
        <button
          aria-label="Switch reading direction"
          title="RTL / LTR"
          onClick={() => dir(!rtl)}
        >
          <Languages />
        </button>
        <button aria-label="Switch theme" onClick={() => theme(!dark)}>
          {dark ? <Sun /> : <Moon />}
        </button>
        <button
          aria-label="Inspector"
          disabled={onBoard}
          onClick={() => screen("right")}
        >
          <PanelRight />
        </button>
      </div>
      <aside className="sidebar">
        <div className="row">
          <h3>Projects</h3>
          <button title="Add project" aria-label="Add project" onClick={add}>
            <Plus />
          </button>
        </div>
        <div className="scroll projects">
          {projects.map((p) => (
            <button
              key={p.id}
              className={project?.id === p.id ? "chosen" : ""}
              title={p.path}
              onClick={() => {
                select(p);
                toggle("");
              }}
            >
              <FolderGit2 />
              <span className="truncate">
                <bdi>{p.name}</bdi>
                <small>
                  {p.platforms
                    .map((platform) =>
                      platform === "kmp"
                        ? "KMP"
                        : platform === "ios"
                          ? "iOS"
                          : platform,
                    )
                    .join(", ") || "Git"}
                </small>
              </span>
              <i className="ms-auto" title={p.status} data-status={p.status} />
            </button>
          ))}
          <button className="add" onClick={add}>
            <Plus />
            Add project
          </button>
        </div>
        {hub && (
          <div className="sideHub">
            <button className="w-full" onClick={() => show(true)}>
              <Cable />
              Connections
              <ChevronRight className="ms-auto" />
            </button>
            {hub.agents
              .filter((a) => a.active)
              .map((a) => (
                <button key={a.provider} onClick={() => show(true)}>
                  <span className={"provider " + a.provider}>
                    {a.provider[0].toUpperCase()}
                  </span>
                  {a.provider}
                  <small className="ms-auto truncate">
                    {a.id || "Default"}
                  </small>
                </button>
              ))}
            <button onClick={() => show(true)}>
              <GitBranch />
              GitHub
              <small className="ms-auto truncate">
                {hub.github || "Default"}
              </small>
            </button>
          </div>
        )}
        {project && (
          <button
            className="muted"
            onClick={async () => {
              if (
                await confirmAction(
                  "Remove this project from your office? Files will stay on disk.",
                )
              ) {
                await api(path, undefined, { method: "DELETE" });
                void update();
              }
            }}
          >
            <Trash2 />
            Forget project
          </button>
        )}
      </aside>
      <main aria-busy={waiting}>
        {notice && !modal && (
          <div role="status">
            {notice}
            {committed && !state?.task && (
              <button
                onClick={async () => {
                  if (await confirmAction("Push the current branch to origin?"))
                    await send("action", { action: "push", head: committed });
                }}
              >
                Push
              </button>
            )}
            <button aria-label="Dismiss" onClick={() => say("")}>
              <X />
            </button>
          </div>
        )}
        {!project ? (
          <div className="welcome">
            <Bot role="lead" />
            <h2>Open your first project</h2>
            <button className="primary" onClick={add}>
              <Plus />
              Add project
            </button>
          </div>
        ) : !configured ? (
          <Setup path={path} send={send} />
        ) : state && onBoard ? (
          <Board
            path={path}
            state={state}
            version={boardVersion}
            send={send}
            openOffice={() => {
              setChannel("lead");
              open("office");
            }}
          />
        ) : state ? (
          <>
            <Stage
              state={state}
              focus={focus}
              channel={channel}
              hub={hub}
              send={send}
              select={(s) => {
                setChannel(s);
                inspect(s);
                toggle(matchMedia("(max-width:1040px)").matches ? "right" : "");
              }}
            />
            <Lead
              state={state}
              logs={logs}
              channel={channel}
              onChannel={(role) => {
                setChannel(role);
                inspect(role === "lead" ? "" : role);
              }}
              send={send}
              path={path}
            />
          </>
        ) : (
          <p className="p-5">Opening office…</p>
        )}
      </main>
      {state && !onBoard && (
        <Inspector
          path={path}
          state={state}
          logs={logs}
          focus={focus}
          clear={() => inspect("")}
          send={send}
        />
      )}
      {hub && modal && (
        <Connections
          hub={hub}
          path={path}
          send={send}
          close={() => {
            show(false);
            say("");
          }}
          error={notice}
        />
      )}
    </div>
  );
}

function App() {
  const [projects, list] = useState<Project[]>(),
    [id, pick] = useState(""),
    [adding, add] = useState<false | { path?: string; error?: string }>(false),
    [error, fail] = useState("");
  const update = useCallback(async () => {
    const ps = await api<Project[]>("");
    list(ps);
    fail("");
  }, []);
  useEffect(() => {
    let mounted = true;
    const start = async () => {
      try {
        await connect();
        await update();
      } catch (e) {
        fail(String(e));
        if (mounted && native)
          setTimeout(() => {
            if (mounted) void start();
          }, 3000);
      }
    };
    void start();
    const timer = setInterval(() => {
      if (!document.hidden) void update().catch(() => {});
    }, 5000);
    return () => {
      mounted = false;
      clearInterval(timer);
    };
  }, [update]);
  const project = projects?.find((p) => p.id === id) || projects?.[0];
  function select(p: Project) {
    pick(p.id);
    void api("/" + p.id + "/open", {})
      .then(update)
      .catch((e) => fail(e.message));
  }
  if (!projects)
    return (
      <div className="onboard">
        <Layers3 />
        <h2>Mobile Harness</h2>
        {error ? (
          <>
            {native ? (
              <>
                <p>
                  Install the local CLI, then set up your providers and Guard
                  hooks. This window checks again automatically.
                </p>
                <pre>
                  pipx install git+https://github.com/Hamoda96/mobile-harness
                  {"\n"}mobile-harness setup global
                </pre>
              </>
            ) : (
              <p>
                Open a fresh private link from <code>harness ui</code>.
              </p>
            )}
            <small>{error}</small>
          </>
        ) : (
          <p>Connecting to your local office…</p>
        )}
      </div>
    );
  const openProjectPicker = async () => {
    if (native) {
      try {
        const { open } = await import("@tauri-apps/plugin-dialog");
        const picked = await open({
          directory: true,
          title: "Choose a Git project folder",
        });
        if (typeof picked !== "string" || !picked) return;
        try {
          const added = await api<Project>("", { path: picked });
          list((prev) => [
            added,
            ...(prev || []).filter((x) => x.id !== added.id),
          ]);
          pick(added.id);
          return;
        } catch (e) {
          add({ path: picked, error: String(e) });
          return;
        }
      } catch {
        // Fall back to the in-app folder browser if native dialog fails.
      }
    }
    add({});
  };
  return (
    <>
      <Office
        key={project?.id}
        {...{ projects, project, select, update }}
        add={() => void openProjectPicker()}
      />
      {adding && (
        <Add
          initialPath={adding.path}
          initialError={adding.error}
          close={() => add(false)}
          done={(p) => {
            list([p, ...projects.filter((x) => x.id !== p.id)]);
            pick(p.id);
            add(false);
          }}
        />
      )}
    </>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
