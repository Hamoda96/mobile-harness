import { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowUp,
  Bug,
  CheckSquare,
  Download,
  ExternalLink,
  Play,
  Plus,
  Search,
  Sparkles,
  Trash2,
} from "lucide-react";
import type { BoardData, Card, Column, Send, State } from "./types";
import { api, confirmAction } from "./api";
import { GuardCard } from "./Cards";
import { Modal } from "./Connections";
import { VoiceControls } from "./Voice";

export const columns: [Column, string][] = [
  ["backlog", "Backlog"],
  ["todo", "To do"],
  ["in_progress", "In progress"],
  ["done", "Done"],
];
const trackers: Record<string, string> = {
  "zoho-sprints": "Zoho Sprints",
  linear: "Linear",
  jira: "Jira",
  github: "GitHub Issues",
  youtrack: "YouTrack",
  other: "Another tracker",
};
const scopes: Record<string, string> = {
  mine: "My open tasks",
  sprint: "My tasks in the current sprint",
  all: "Every open task in the project",
};
const PAGE = 50;

/** The same move the server makes, so a dropped card does not jump back first. */
export function place(
  cards: Card[],
  id: string,
  column: Column,
  before = "",
): Card[] {
  const card = cards.find((c) => c.id === id);
  if (!card || before === id) return cards;
  const rest = cards.filter((c) => c.id !== id);
  const at = before ? rest.findIndex((c) => c.id === before) : -1;
  rest.splice(at < 0 ? rest.length : at, 0, { ...card, column });
  return rest;
}

export function matching(cards: Card[], query: string) {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  return cards.filter((c) => {
    const text = [c.id, c.key, c.title, c.status, c.sprint, c.type]
      .join(" ")
      .toLowerCase();
    return words.every((w) => text.includes(w));
  });
}

export function importRequest(tool: string, project: string, scope: string) {
  const name = trackers[tool] || tool;
  const where = project.trim() ? `, project "${project.trim()}"` : "";
  return `Import tasks from ${tool === "other" ? "our tracker" : name}${where} into this project's board: ${scopes[scope].toLowerCase()}.`;
}

export function CardView({
  card,
  canStart,
  open,
  start,
  drag,
  drop,
}: {
  card: Card;
  canStart: boolean;
  open: () => void;
  start: () => void;
  drag: (id: string) => void;
  drop: (before: string) => void;
}) {
  const [over, hover] = useState(false);
  return (
    <article
      className={"boardCard " + card.type + (over ? " over" : "")}
      draggable
      onDragStart={(e) => {
        e.dataTransfer.setData("text/plain", card.id);
        e.dataTransfer.effectAllowed = "move";
        drag(card.id);
      }}
      onDragEnd={() => drag("")}
      onDragOver={(e) => {
        e.preventDefault();
        hover(true);
      }}
      onDragLeave={() => hover(false)}
      onDrop={(e) => {
        e.preventDefault();
        e.stopPropagation();
        hover(false);
        drop(card.id);
      }}
    >
      <button className="cardTitle" dir="auto" onClick={open}>
        {card.title}
      </button>
      <div className="cardMeta">
        {card.type === "bug" ? (
          <Bug aria-label="Bug" />
        ) : card.type === "feature" ? (
          <Sparkles aria-label="Feature" />
        ) : (
          <CheckSquare aria-label="Task" />
        )}
        <small>
          <bdi>{card.key ? `#${card.key.replace(/^#/, "")}` : card.id}</bdi>
        </small>
        {card.status && (
          <small className="cardStatus" title={card.sprint}>
            <bdi>{card.status}</bdi>
          </small>
        )}
        {(card.column === "backlog" || card.column === "todo") && (
          <button
            className="cardStart"
            aria-label={`Start ${card.id}`}
            title={
              canStart
                ? "Give it to the team"
                : "The Lead is busy, or a task is still open"
            }
            disabled={!canStart}
            onClick={start}
          >
            <Play />
            Start
          </button>
        )}
      </div>
    </article>
  );
}

function CardDialog({
  card,
  change,
  close,
  canStart,
  start,
}: {
  card: Card;
  change: (data: object) => Promise<boolean>;
  close: () => void;
  canStart: boolean;
  start: () => void;
}) {
  const [title, setTitle] = useState(card.title),
    [notes, setNotes] = useState(card.notes),
    [type, setType] = useState(card.type),
    [column, setColumn] = useState<Column>(card.column);
  return (
    <Modal title={card.id} close={close}>
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          const edited =
            title !== card.title || notes !== card.notes || type !== card.type;
          if (
            edited &&
            !(await change({ action: "edit", id: card.id, title, notes, type }))
          )
            return;
          if (
            column !== card.column &&
            !(await change({ action: "move", id: card.id, column }))
          )
            return;
          close();
        }}
      >
        {card.source && (
          <p>
            {trackers[card.source] || card.source} <bdi>{card.key}</bdi>
            {card.status && (
              <>
                {" · "}
                <bdi>{card.status}</bdi>
              </>
            )}
            {card.sprint && (
              <>
                {" · "}
                <bdi>{card.sprint}</bdi>
              </>
            )}
            {card.url && (
              <a href={card.url} target="_blank" rel="noreferrer noopener">
                {" "}
                Open <ExternalLink className="inline" />
              </a>
            )}
          </p>
        )}
        {card.task && (
          <p>
            Team task <bdi>{card.task}</bdi>
          </p>
        )}
        <label>
          Title
          <textarea
            dir="auto"
            rows={2}
            required
            maxLength={300}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />
        </label>
        <label>
          Details
          <textarea
            dir="auto"
            rows={6}
            maxLength={8000}
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
          />
        </label>
        <div className="boardFields">
          <label>
            Column
            <select
              value={column}
              onChange={(e) => setColumn(e.target.value as Column)}
            >
              {columns.map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label>
            Type
            <select value={type} onChange={(e) => setType(e.target.value)}>
              <option value="task">Task</option>
              <option value="bug">Bug</option>
              <option value="feature">Feature</option>
            </select>
          </label>
        </div>
        <footer>
          <button className="primary" disabled={!title.trim()}>
            Save
          </button>
          {card.column !== "done" && card.column !== "in_progress" && (
            <button type="button" disabled={!canStart} onClick={start}>
              <Play />
              Start with the team
            </button>
          )}
          <button
            type="button"
            className="danger ms-auto"
            onClick={async () => {
              if (
                (await confirmAction("Delete this card from the board?")) &&
                (await change({ action: "remove", id: card.id }))
              )
                close();
            }}
          >
            <Trash2 />
            Delete
          </button>
        </footer>
      </form>
    </Modal>
  );
}

function ImportDialog({
  board,
  busy,
  close,
  run,
}: {
  board: BoardData;
  busy: boolean;
  close: () => void;
  run: (tool: string, project: string, scope: string) => Promise<void>;
}) {
  const [tool, setTool] = useState(
      board.source.tool || board.trackers[0]?.tool || "zoho-sprints",
    ),
    [project, setProject] = useState(board.source.project || ""),
    [scope, setScope] = useState(
      board.source.scope && board.source.scope in scopes
        ? board.source.scope
        : "mine",
    );
  const ready =
    tool === "github" || board.trackers.some((t) => t.tool === tool);
  return (
    <Modal title="Import tasks" close={close}>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void run(tool, project, scope);
        }}
      >
        <p>
          Your Lead reads the tracker and fills the board. Nothing changes in
          the tracker. Import again at any time to update the same cards.
        </p>
        <label>
          From
          <select value={tool} onChange={(e) => setTool(e.target.value)}>
            {Object.entries(trackers).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
        </label>
        {!ready && (
          <p className="amber">
            No server for it was found in this project. If your Lead cannot read
            it, run <bdi>mobile-harness connections import</bdi> in your
            terminal, then <bdi>mobile-harness mcp add</bdi> with its name.
          </p>
        )}
        <label>
          Project there
          <input
            dir="auto"
            maxLength={120}
            placeholder="Its name in the tracker"
            value={project}
            onChange={(e) => setProject(e.target.value)}
          />
        </label>
        <label>
          What to bring
          <select value={scope} onChange={(e) => setScope(e.target.value)}>
            {Object.entries(scopes).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <footer>
          <button className="primary" disabled={busy}>
            <Download />
            {busy ? "The Lead is busy" : "Import"}
          </button>
        </footer>
      </form>
    </Modal>
  );
}

function AddCard({
  column,
  add,
}: {
  column: Column;
  add: (title: string, column: Column) => Promise<boolean>;
}) {
  const [open, show] = useState(false),
    [title, write] = useState("");
  const save = async () => {
    if (title.trim() && (await add(title, column))) write("");
  };
  if (!open)
    return (
      <button className="addCard" onClick={() => show(true)}>
        <Plus />
        Add card
      </button>
    );
  return (
    <textarea
      autoFocus
      dir="auto"
      rows={2}
      maxLength={300}
      aria-label="New card title"
      placeholder="Title, then Enter"
      value={title}
      onChange={(e) => write(e.target.value)}
      onBlur={() => !title.trim() && show(false)}
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          write("");
          show(false);
        }
        if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
          e.preventDefault();
          void save();
        }
      }}
    />
  );
}

export function Board({
  path,
  state,
  version,
  send,
  openOffice,
}: {
  path: string;
  state: State;
  version: number;
  send: Send;
  openOffice: () => void;
}) {
  const [board, set] = useState<BoardData>(),
    [error, fail] = useState(""),
    [query, search] = useState(""),
    [opened, open] = useState(""),
    [importing, showImport] = useState(false),
    [dragged, drag] = useState(""),
    [target, aim] = useState(""),
    [limits, more] = useState<Record<string, number>>({}),
    [text, write] = useState(""),
    [asked, ask] = useState(false);
  const turn = useRef(0),
    form = useRef<HTMLFormElement>(null);
  const load = useCallback(async () => {
    const mine = ++turn.current;
    try {
      const next = await api<BoardData>(path + "/board");
      if (mine !== turn.current) return;
      set(next);
      fail("");
    } catch (e) {
      if (mine === turn.current) fail(String(e));
    }
  }, [path]);
  useEffect(() => {
    void load();
    return () => {
      turn.current++;
    };
  }, [load, version]);
  const change = async (data: object) => {
    const ok = await send("board", data);
    await load();
    return ok;
  };
  const tell = async (message: string) => {
    const ok = await send("chat", { text: message });
    if (ok) ask(true);
    return ok;
  };
  const start = async (card: Card) => {
    if (await tell(`Start board card ${card.id}.`)) openOffice();
  };
  const move = (column: Column, before = "") => {
    aim("");
    if (!dragged || !board) return;
    turn.current++; // an older answer must not undo what is on screen
    set({ ...board, cards: place(board.cards, dragged, column, before) });
    void change({ action: "move", id: dragged, column, before });
    drag("");
  };
  if (!board)
    return error ? (
      <p role="alert" className="p-5">
        {error}
      </p>
    ) : (
      <p className="p-5">Opening board…</p>
    );
  const canStart = !state.busy && !state.task;
  const card = board.cards.find((c) => c.id === opened);
  const shown = matching(board.cards, query);
  const reply = state.busy
    ? state.partial || "Working on it…"
    : state.messages.at(-1)?.role === "lead"
      ? state.messages.at(-1)!.text
      : "";
  return (
    <section className="board">
      <header className="boardHeader">
        <label className="boardSearch">
          <Search />
          <input
            dir="auto"
            aria-label="Search cards"
            placeholder="Search cards"
            value={query}
            onChange={(e) => search(e.target.value)}
          />
        </label>
        {error && <small role="alert">{error}</small>}
        <button className="secondary ms-auto" onClick={() => showImport(true)}>
          <Download />
          Import tasks
        </button>
      </header>
      <div className="boardColumns">
        {columns.map(([key, label]) => {
          const all = shown.filter((c) => c.column === key);
          // The newest finished work first; the other columns keep your order.
          if (key === "done") all.reverse();
          const limit = limits[key] || PAGE;
          return (
            <section
              key={key}
              aria-label={label}
              className={
                "boardColumn " + key + (target === key && dragged ? " over" : "")
              }
              onDragOver={(e) => {
                e.preventDefault();
                aim(key);
              }}
              onDrop={(e) => {
                e.preventDefault();
                move(key);
              }}
            >
              <h3>
                <i />
                {label}
                <small>{all.length}</small>
              </h3>
              <div className="scroll boardCards">
                {all.slice(0, limit).map((c) => (
                  <CardView
                    key={c.id}
                    card={c}
                    canStart={canStart}
                    open={() => open(c.id)}
                    start={() => void start(c)}
                    drag={drag}
                    drop={(before) => move(key, key === "done" ? "" : before)}
                  />
                ))}
                {all.length > limit && (
                  <button
                    className="addCard"
                    onClick={() => more({ ...limits, [key]: limit + PAGE })}
                  >
                    Show {Math.min(PAGE, all.length - limit)} more
                  </button>
                )}
                {!all.length && (
                  <p className="boardEmpty">
                    {query ? "No match" : "No cards yet"}
                  </p>
                )}
              </div>
              <AddCard
                column={key}
                add={(title, column) =>
                  change({ action: "add", title, column })
                }
              />
            </section>
          );
        })}
      </div>
      <div className="boardLead">
        {state.approvals.map((a) => (
          <GuardCard key={a.id} approval={a} send={send} />
        ))}
        {(asked || state.busy) && reply && (
          <div className="boardReply">
            <b>Lead</b>
            <p dir="auto" aria-live="polite">
              {reply}
            </p>
            <button onClick={openOffice}>Open chat</button>
          </div>
        )}
        <form
          className="composer"
          ref={form}
          onSubmit={async (e) => {
            e.preventDefault();
            if (text.trim() && !state.busy && (await tell(text))) write("");
          }}
        >
          <textarea
            aria-label="Ask your Lead about the board"
            placeholder="Ask your Lead: add a task to…, move B3 to done, import my tasks…"
            rows={1}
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
          <VoiceControls
            disabled={state.busy}
            onText={(spoken) =>
              write((prev) =>
                prev.trim() ? `${prev.trim()} ${spoken}` : spoken,
              )
            }
          />
          <button
            aria-label="Send message"
            disabled={!text.trim() || state.busy}
            className="primary"
          >
            <ArrowUp />
          </button>
        </form>
      </div>
      {card && (
        <CardDialog
          key={card.id}
          card={card}
          change={change}
          close={() => open("")}
          canStart={canStart}
          start={() => void start(card)}
        />
      )}
      {importing && (
        <ImportDialog
          board={board}
          busy={state.busy}
          close={() => showImport(false)}
          run={async (tool, project, scope) => {
            await send("board", { action: "source", tool, project, scope });
            if (await tell(importRequest(tool, project, scope)))
              showImport(false);
          }}
        />
      )}
    </section>
  );
}
