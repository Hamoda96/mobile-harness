import { useEffect, useState } from "react";
import {
  Check,
  ClipboardList,
  ShieldAlert,
  OctagonAlert,
  FileCode2,
} from "lucide-react";
import type { Approval, Task, Send, Spend } from "./types";
import { aggregate, request, confirmAction } from "./api";
import { names } from "./Stage";

export function Breakdown({ spend }: { spend: Spend }) {
  return (
    <>
      {(["role", "provider"] as const).map((by) => (
        <div key={by} className="breakdown">
          <h4>{by === "role" ? "By agent" : "By provider"}</h4>
          {aggregate(spend.runs, by).map(([key, row]) => (
            <div key={key} className="row">
              <strong>{names[key] || key}</strong>
              <span>{row.units.toLocaleString()} tokens</span>
              <span>{Math.round(row.seconds)}s</span>
              <span>{row.cost === null ? "—" : "$" + row.cost.toFixed(2)}</span>
            </div>
          ))}
        </div>
      ))}
    </>
  );
}

function Evidence({ url, name }: { url: string; name: string }) {
  const [image, set] = useState("");
  const [large, zoom] = useState(false);
  useEffect(() => {
    let objectURL = "";
    const controller = new AbortController();
    request(url, undefined, { signal: controller.signal })
      .then((r) => r.blob())
      .then((blob) => {
        if (!controller.signal.aborted)
          set((objectURL = URL.createObjectURL(blob)));
      })
      .catch(() => {});
    return () => {
      controller.abort();
      URL.revokeObjectURL(objectURL);
    };
  }, [url]);
  return image ? (
    <button className={large ? "zoom" : ""} onClick={() => zoom(!large)}>
      <img src={image} alt={name} />
    </button>
  ) : (
    <span>{name}</span>
  );
}

export function GuardCard({
  approval: a,
  send,
}: {
  approval: Approval;
  send: Send;
}) {
  const decide = (action: string) =>
    send("guard", {
      id: a.id,
      digest: a.digest,
      created_at: a.created_at,
      action,
    });
  return (
    <article className="decision warning">
      <h3>
        <ShieldAlert />
        Guard approval
      </h3>
      <p>
        {a.agent || "Agent"} · {a.kind}
      </p>
      <pre dir="ltr">{a.action}</pre>
      <p dir="auto">{a.reason}</p>
      <footer>
        <button className="primary" onClick={() => decide("allow")}>
          Allow once
        </button>
        <button onClick={() => decide("deny")}>Deny</button>
      </footer>
    </article>
  );
}

export function TaskCard({
  task: t,
  path,
  send,
  spend,
  working,
}: {
  task: Task;
  path: string;
  send: Send;
  spend: Spend;
  working: boolean;
}) {
  const [text, write] = useState(""),
    [item, waiver] = useState("qa"),
    [mode, setMode] = useState("");
  const [by, tested] = useState(t.verified_by || ""),
    [commit, edit] = useState(t.commit);
  const p = t.plan;
  const action = (action: string, data = {}) =>
    send("action", { id: t.id, revision: t.revision, action, ...data });
  const feedback = (label: string, kind: string) => (
    <>
      {mode === kind ? (
        <div className="w-full">
          <textarea
            autoFocus
            dir="auto"
            aria-label={label}
            placeholder={label}
            value={text}
            onChange={(e) => write(e.target.value)}
          />
          <button
            className="primary"
            disabled={!text.trim()}
            onClick={() => action(kind, { text, item })}
          >
            {label}
          </button>
          <button onClick={() => setMode("")}>Back</button>
        </div>
      ) : (
        <button onClick={() => setMode(kind)}>{label}</button>
      )}
    </>
  );
  const rollback = (
    <button
      className="danger"
      onClick={async () =>
        (await confirmAction("Undo agent changes and cancel this task?")) &&
        action("rollback")
      }
    >
      Rollback
    </button>
  );
  const criteria = p?.acceptance?.map((ac) => {
    const qa =
      t.state === "review_ready"
        ? t.qa?.acceptance?.find((x) => x.id === ac.id)
        : undefined;
    return (
      <p dir="auto" key={ac.id}>
        <bdi>AC{ac.id} · </bdi>
        {ac.text}{" "}
        <small>
          {qa?.status} {qa?.evidence || ac.evidence}
        </small>
      </p>
    );
  });
  const title = (
    <h3>
      <ClipboardList />
      <bdi>{t.title}</bdi>
      <small>{t.size}</small>
    </h3>
  );
  if (t.state === "awaiting_answers")
    return (
      <article className="decision">
        {title}
        <h4>Planner questions</h4>
        {t.questions.map((q, i) => (
          <p dir="auto" key={i}>
            {i + 1}. {q}
          </p>
        ))}
        <textarea
          dir="auto"
          placeholder="Write your answers…"
          value={text}
          onChange={(e) => write(e.target.value)}
        />
        <button
          className="primary"
          disabled={!text.trim()}
          onClick={() => action("answer", { text })}
        >
          Submit answers
        </button>
      </article>
    );
  if (t.state === "plan_ready" && p) {
    const touchedFiles = Array.from(
      new Set(p.steps.flatMap((s) => s.files || [])),
    );
    const hasDetails =
      Boolean(p.acceptance?.length) ||
      Boolean(touchedFiles.length) ||
      Boolean(p.assumptions?.length) ||
      Boolean(p.risks?.length);
    return (
      <article className="decision">
        {title}
        <h4>You asked</h4>
        {p.you_asked?.map((s, i) => (
          <p dir="auto" key={i}>
            • {s}
          </p>
        ))}
        <h4>What will happen · v{t.counters.plan_version}</h4>
        {p.steps.map((s) => (
          <p dir="auto" key={s.n}>
            {s.n}. {s.text}
          </p>
        ))}
        <footer>
          {!mode && (
            <button className="primary" onClick={() => action("approve")}>
              <Check />
              Approve &amp; start
            </button>
          )}
          {feedback("Revise plan", "revise")}
        </footer>
        {hasDetails && (
          <details className="optionalClose">
            <summary className="muted">
              Technical details · {p.acceptance?.length || 0} criteria,{" "}
              {touchedFiles.length} file{touchedFiles.length === 1 ? "" : "s"}
              {p.risks?.length ? `, ${p.risks.length} risk${p.risks.length === 1 ? "" : "s"}` : ""}
            </summary>
            {touchedFiles.length > 0 && (
              <div>
                <h4>Files</h4>
                {touchedFiles.map((f) => (
                  <code key={f} dir="ltr">
                    {f}
                  </code>
                ))}
              </div>
            )}
            {p.acceptance?.length > 0 && (
              <div>
                <h4>Acceptance criteria</h4>
                {criteria}
              </div>
            )}
            {(["assumptions", "risks"] as const).map((k) =>
              p[k]?.length ? (
                <div key={k}>
                  <h4>{k}</h4>
                  {p[k].map((s, i) => (
                    <p dir="auto" key={i}>
                      {s}
                    </p>
                  ))}
                </div>
              ) : null,
            )}
          </details>
        )}
      </article>
    );
  }
  if (t.state === "blocked")
    return (
      <article className="decision warning">
        <h3>
          <OctagonAlert />
          Task blocked
        </h3>
        <p dir="auto">{t.blocked_reason}</p>
        {mode === "waive" && (
          <label>
            Finding or QA
            <input value={item} onChange={(e) => waiver(e.target.value)} />
          </label>
        )}
        <footer>
          <button className="primary" onClick={() => action("include-edits")}>
            Include my edits
          </button>
          <button onClick={() => action("retry")}>Retry</button>
          {feedback("Waive", "waive")}
          {rollback}
          <button
            onClick={async () =>
              (await confirmAction("Cancel this task and keep its files?")) &&
              action("cancel")
            }
          >
            Cancel
          </button>
        </footer>
      </article>
    );
  if (t.state === "review_ready")
    return (
      <article className="decision">
        {title}
        <h4>Review ready</h4>
        {[...new Set([...t.agent_files, ...t.user_files])].map((f) => (
          <code dir="ltr" key={f}>
            <FileCode2 />
            {f}
          </code>
        ))}
        {criteria}
        <h4>
          Checks · {t.checks?.status || "No receipt"} / QA ·{" "}
          {t.qa?.verdict || "No review"}
        </h4>
        {t.checks?.notes?.map((n, i) => (
          <p key={i} dir="auto">
            {n}
          </p>
        ))}
        <p dir="auto">{t.qa?.summary}</p>
        {[...t.findings, ...(t.qa?.findings || [])].map((f, i) => (
          <p key={i} dir="auto">
            <bdi>
              {f.severity} · {f.file} {f.line}
            </bdi>{" "}
            {f.problem || f.message}
          </p>
        ))}
        {t.device && (
          <p dir="auto">
            {t.device.status} {t.device.summary}
          </p>
        )}
        <div className="gallery">
          {t.evidence.map((name) => (
            <Evidence
              key={name}
              name={name}
              url={
                path +
                "/evidence/" +
                encodeURIComponent(t.id) +
                "/" +
                encodeURIComponent(name)
              }
            />
          ))}
        </div>
        <Breakdown spend={spend} />
        <footer>
          <button
            className="primary"
            onClick={() => action("close", { text: "" })}
          >
            <Check />
            Done (keep changes)
          </button>
          {feedback("Request change", "change")}
          {rollback}
        </footer>
        <details className="optionalClose">
          <summary className="muted">
            Optional: commit, push, or record device test
          </summary>
          <label>
            Tested by
            <select
              value={t.verified_by || by}
              onChange={async (e) => {
                const v = e.target.value;
                if (await action("tested", { by: v })) tested(v);
              }}
            >
              <option value="" disabled>
                Select…
              </option>
              {(t.device?.status === "PASS"
                ? ["user", "agent", "both", "not_tested"]
                : ["user", "not_tested"]
              ).map((v) => (
                <option key={v} value={v}>
                  {v.replace("_", " ")}
                </option>
              ))}
            </select>
          </label>
          <label>
            Commit message
            <input
              dir="auto"
              value={commit}
              onChange={(e) => edit(e.target.value)}
            />
          </label>
          <footer>
            <button
              disabled={!commit.trim()}
              onClick={async () =>
                (await confirmAction(
                  `Commit the task's changes with message:\n\n"${commit.trim()}"?`,
                )) && action("close", { text: commit, confirm_commit: true })
              }
            >
              Commit &amp; close
            </button>
            <button
              onClick={async () =>
                (await confirmAction(
                  "Push existing commits to origin? Uncommitted changes stay local.",
                )) && action("push")
              }
            >
              Push
            </button>
            <button onClick={() => action("include-edits")}>
              Include my edits
            </button>
          </footer>
        </details>
      </article>
    );
  return (
    <article className="decision">
      {title}
      <p>{t.state.replaceAll("_", " ")}</p>
      {!working && <button onClick={() => action("run")}>Resume team</button>}
    </article>
  );
}
