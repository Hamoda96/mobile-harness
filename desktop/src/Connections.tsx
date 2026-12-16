import { useState, useEffect, useCallback } from "react";
import {
  ArrowUp,
  Cable,
  Folder,
  FolderGit2,
  FolderOpen,
  Plus,
  X,
} from "lucide-react";
import type { Agent, Hub, Send, Project } from "./types";
import { api, native } from "./api";

export function Modal({
  title,
  close,
  children,
}: {
  title: string;
  close: () => void;
  children: React.ReactNode;
}) {
  return (
    <dialog
      ref={(d) => {
        if (d && !d.open) d.showModal();
      }}
      onCancel={close}
    >
      <header>
        <h2>{title}</h2>
        <button aria-label="Close" onClick={close}>
          <X />
        </button>
      </header>
      {children}
    </dialog>
  );
}
type BrowseListing = {
  path: string;
  parent: string;
  isGit: boolean;
  quick: { label: string; path: string }[];
  entries: {
    name: string;
    path: string;
    isGit: boolean;
    configured: boolean;
  }[];
};

export function Add({
  done,
  close,
  initialPath = "",
  initialError = "",
}: {
  done: (p: Project) => void;
  close: () => void;
  initialPath?: string;
  initialError?: string;
}) {
  const [path, set] = useState(initialPath),
    [listing, setListing] = useState<BrowseListing>(),
    [loading, setLoading] = useState(false),
    [error, fail] = useState(initialError);

  const loadDir = useCallback(async (target = "") => {
    setLoading(true);
    try {
      const qs = target ? "?path=" + encodeURIComponent(target) : "";
      const next = await api<BrowseListing>("/browse" + qs);
      setListing(next);
      set(next.path);
    } catch (e) {
      fail(String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadDir(initialPath);
  }, [loadDir, initialPath]);

  const addPath = async (target: string) => {
    fail("");
    try {
      done(await api<Project>("", { path: target }));
    } catch (e) {
      fail(String(e));
    }
  };

  const openNative = async () => {
    fail("");
    const { open } = await import("@tauri-apps/plugin-dialog");
    const pick = await open({
      directory: true,
      title: "Choose a Git project folder",
    });
    if (typeof pick === "string" && pick) {
      await addPath(pick);
    }
  };

  return (
    <Modal title="Add project" close={close}>
      <div className="folderBrowser">
        {native && (
          <button type="button" className="primary" onClick={openNative}>
            <FolderOpen />
            Choose folder in Finder…
          </button>
        )}
        {listing && listing.quick.length > 0 && (
          <div className="quickFolders">
            {listing.quick.map((q) => (
              <button
                key={q.path}
                type="button"
                className={listing.path === q.path ? "chip" : ""}
                onClick={() => void loadDir(q.path)}
              >
                {q.label}
              </button>
            ))}
          </div>
        )}
        {listing && (
          <>
            <div className="folderBar">
              <button
                type="button"
                aria-label="Parent folder"
                disabled={!listing.parent || loading}
                onClick={() => listing.parent && void loadDir(listing.parent)}
              >
                <ArrowUp />
              </button>
              <code dir="ltr" title={listing.path}>
                {listing.path}
              </code>
              {listing.isGit && (
                <button
                  type="button"
                  className="primary"
                  onClick={() => void addPath(listing.path)}
                >
                  Open this repo
                </button>
              )}
            </div>
            <div className="folderList">
              {loading && <p className="muted">Reading folders…</p>}
              {!loading && listing.entries.length === 0 && (
                <p className="muted">No subfolders here.</p>
              )}
              {!loading &&
                listing.entries.map((entry) => (
                  <div className="folderRow" key={entry.path}>
                    <button
                      type="button"
                      onClick={() => void loadDir(entry.path)}
                      title={entry.path}
                    >
                      {entry.isGit ? <FolderGit2 /> : <Folder />}
                      <span className="truncate" dir="ltr">
                        {entry.name}
                      </span>
                      {entry.isGit && <span className="gitTag">Git</span>}
                    </button>
                    {entry.isGit && (
                      <button
                        type="button"
                        className="secondary"
                        onClick={() => void addPath(entry.path)}
                      >
                        Select
                      </button>
                    )}
                  </div>
                ))}
            </div>
          </>
        )}
        {error && <p role="alert">{error}</p>}
        <details>
          <summary className="muted" style={{ cursor: "pointer", fontSize: 12 }}>
            Or enter a folder path manually
          </summary>
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              await addPath(path);
            }}
          >
            <input
              dir="ltr"
              placeholder="/path/to/git/project"
              value={path}
              onChange={(e) => set(e.target.value)}
              required
            />
            <button className="secondary">Add path</button>
          </form>
        </details>
      </div>
    </Modal>
  );
}
type SetupOptions = {
  platforms: string[];
  providers: string[];
  accounts: string[];
  architecture: Record<string, string[]>;
  connections: string[];
};
export function Setup({ path, send }: { path: string; send: Send }) {
  const [opts, set] = useState<SetupOptions>(),
    [error, fail] = useState("");
  const [page, step] = useState(0);
  useEffect(() => {
    api<SetupOptions>(path + "/setup")
      .then(set)
      .catch((e) => fail(e.message));
  }, [path]);
  if (!opts) return <p>{error || "Detecting platforms…"}</p>;
  return (
    <div className="setup scroll">
      <h2>Set up project</h2>
      <p>
        Step {page + 1} of 2 ·{" "}
        {opts.platforms.join(", ") || "No mobile platforms detected"}
      </p>
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          if (!page) {
            step(1);
            return;
          }
          const data = new FormData(e.currentTarget);
          await send("setup", {
            ...Object.fromEntries(data),
            providers: data.getAll("providers"),
            connections: data.getAll("connections"),
            architecture: Object.fromEntries(
              Object.keys(opts.architecture).map((p) => [p, data.get(p)]),
            ),
          });
        }}
      >
        <div hidden={page !== 0}>
          <label>
            Backend
            <select name="backend">
              {["staging", "development", "local", "test", "qa"].map((n) => (
                <option key={n}>{n}</option>
              ))}
            </select>
          </label>
          <h4>Providers allowed to see this code</h4>
          {opts.providers.map((n) => (
            <label className="check" key={n}>
              <input
                type="checkbox"
                defaultChecked
                name="providers"
                value={n}
              />
              {n}
            </label>
          ))}
          <label>
            Lead
            <select name="lead">
              {opts.providers.map((n) => (
                <option key={n}>{n}</option>
              ))}
            </select>
          </label>
          {Object.entries(opts.architecture).map(([p, values]) => (
            <label key={p}>
              {p} architecture
              <select name={p}>
                <option value="existing">Follow existing code</option>
                {values.map((v) => (
                  <option key={v}>{v}</option>
                ))}
              </select>
            </label>
          ))}
        </div>
        <div hidden={!page}>
          <label>
            GitHub identity
            <select name="account">
              <option value="">Keep Git defaults</option>
              {opts.accounts.map((n) => (
                <option key={n}>{n}</option>
              ))}
            </select>
          </label>
          <h4>Enable saved connections</h4>
          {opts.connections.map((n) => (
            <label className="check" key={n}>
              <input type="checkbox" name="connections" value={n} />
              {n}
            </label>
          ))}
          <p>
            Setup writes local project settings, scans the repository and
            updates Lead instructions in AGENTS.md and CLAUDE.md. Selected
            accounts also update project Git and MCP settings.
          </p>
          <button type="button" onClick={() => step(0)}>
            Back
          </button>
        </div>
        <button className="primary">{page ? "Finish setup" : "Next"}</button>
      </form>
    </div>
  );
}

function NewConnection({ send, done }: { send: Send; done: () => void }) {
  const [kind, set] = useState("claude");
  return (
    <form
      onSubmit={async (e) => {
        e.preventDefault();
        if (
          await send("add", Object.fromEntries(new FormData(e.currentTarget)))
        )
          done();
      }}
    >
      <label>
        Account type
        <select name="kind" value={kind} onChange={(e) => set(e.target.value)}>
          {["claude", "codex", "agy", "github", "mcp"].map((n) => (
            <option key={n}>{n}</option>
          ))}
        </select>
      </label>
      <label>
        Short name
        <input name="name" placeholder="work" required />
      </label>
      {kind === "mcp" ? (
        <>
          <label>
            Public HTTPS server URL
            <input required name="url" type="url" dir="ltr" />
          </label>
          <p>
            For private URLs or credentials use <code>harness connect</code> in
            your terminal.
          </p>
        </>
      ) : (
        <>
          <label>
            Email
            <input
              name="email"
              type="email"
              dir="ltr"
              required={kind === "github"}
            />
          </label>
          {kind === "github" ? (
            <>
              <label>
                GitHub login
                <input name="login" required />
              </label>
              <label>
                Commit author
                <input name="author" required />
              </label>
            </>
          ) : (
            kind !== "agy" && (
              <label>
                Profile directory
                <input name="dir" placeholder="CLI default" dir="ltr" />
              </label>
            )
          )}
        </>
      )}
      <footer>
        <button type="button" onClick={done}>
          Back
        </button>
        <button className="primary">Save account</button>
      </footer>
    </form>
  );
}
export function Connections({
  hub,
  path,
  send,
  close,
  error,
}: {
  hub: Hub;
  path: string;
  send: Send;
  close: () => void;
  error: string;
}) {
  const [add, set] = useState(false),
    [accounts, update] = useState<Agent[]>([]);
  useEffect(() => {
    const controller = new AbortController();
    api<Agent[]>(path + "/accounts", undefined, { signal: controller.signal })
      .then(update)
      .catch(() => {});
    return () => controller.abort();
  }, [path, hub]);
  const swap = (kind: string, target: string, family?: string) =>
    send("switch", { kind, target, family });
  return (
    <Modal title="Connections & accounts" close={close}>
      {error && <p role="status">{error}</p>}
      {add ? (
        <NewConnection send={send} done={() => set(false)} />
      ) : (
        <>
          <button className="secondary" onClick={() => set(true)}>
            <Plus />
            New profile or connection
          </button>
          <label>
            Project Lead
            <select
              value={hub.lead}
              onChange={(e) => swap("lead", e.target.value)}
            >
              {hub.allowed.map((n) => (
                <option key={n}>{n}</option>
              ))}
            </select>
          </label>
          <h3>CLI profiles</h3>
          {hub.agents.map((a) => {
            const live = accounts.find(
              (b) => b.id === a.id && b.provider === a.provider,
            );
            return (
              <div className="account" key={a.provider + a.id}>
                <button
                  className={a.active ? "chip" : ""}
                  onClick={() => swap(a.provider, a.id || "none")}
                >
                  {a.provider} / {a.id || "default"} {a.active && "✓"}
                </button>
                <small className={live?.ok ? "green" : "muted"}>
                  {live?.email || a.email}{" "}
                  {a.cooldown ||
                    (!live
                      ? "Checking…"
                      : live.ok
                        ? "Signed in"
                        : live.ok === false
                          ? "Signed out"
                          : "Unknown")}
                </small>
                {!live?.ok && <code dir="ltr">{a.login}</code>}
              </div>
            );
          })}
          <h3>GitHub & paired MCP</h3>
          <div className="flex flex-wrap gap-1">
            {[{ id: "", email: "Git default" }, ...hub.accounts].map((a) => (
              <button
                className={a.id === hub.github ? "chip" : ""}
                key={a.id}
                onClick={() => swap("github", a.id || "none")}
              >
                {a.id} {a.email}
              </button>
            ))}
          </div>
          <h3>
            <Cable />
            MCP services
          </h3>
          {Array.from(new Set(hub.services.map((s) => s.family)))
            .sort()
            .map((family) => (
              <div key={family}>
                <h4>{family}</h4>
                {hub.services
                  .filter((s) => s.family === family)
                  .map((s) => (
                    <div className="account" key={s.name}>
                      <button
                        className={s.active ? "chip" : ""}
                        disabled={s.manual}
                        title={s.detail}
                        onClick={() =>
                          swap("mcp", s.active ? "off" : s.name, family)
                        }
                      >
                        {s.name}{" "}
                        {s.manual ? "· manual" : s.active ? "· on ✓" : "· off"}
                      </button>
                      <button onClick={() => send("probe", { name: s.name })}>
                        Check / sign in
                      </button>
                    </div>
                  ))}
              </div>
            ))}
        </>
      )}
    </Modal>
  );
}
