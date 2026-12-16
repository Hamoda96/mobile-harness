import { it, expect, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { TaskCard, GuardCard } from "./Cards";
import { Stage } from "./Stage";
import type { Run, Task, State, Approval } from "./types";
import { aggregate, parseFrame } from "./api";

vi.mock("@tauri-apps/api/core", () => ({ isTauri: () => false }));
it("ignores heartbeats and reads RTL stream frames", () => {
  expect(parseFrame(": keepalive")).toBeUndefined();
  expect(
    parseFrame('event: chat_delta\ndata: {"text":"مرحبا"}')?.data.text,
  ).toBe("مرحبا");
});
it("groups agent usage without inventing costs", () => {
  const r = {
    role: "planner",
    provider: "claude",
    duration_s: 3,
    cost: null,
    units: 115,
  } as Run;
  expect(aggregate([r, r], "role")[0][1]).toEqual({
    units: 230,
    seconds: 6,
    cost: null,
  });
  expect(
    aggregate([r, { ...r, role: "qa", cost: 1 }], "provider")[0][1].cost,
  ).toBe(1);
});
it("renders plans and questions as isolated text", () => {
  const task: Task = {
    revision: "v1",
    id: "1",
    type: "feature",
    size: "M",
    updated_at: "",
    agent_files: [],
    user_files: [],
    blocked_reason: "",
    verified_by: "",
    questions: [],
    commit: "",
    findings: [],
    evidence: [],
    title: "Search",
    state: "plan_ready",
    counters: { plan_version: 2 },
    plan: {
      acceptance: [],
      risks: [],
      assumptions: [],
      you_asked: ["بدء"],
      steps: [{ n: 1, text: "Index", files: ["A.kt"] }],
    },
  };
  const card = (task: Task) =>
    renderToStaticMarkup(
      <TaskCard
        task={task}
        working={false}
        spend={{ runs: [], history: [] }}
        path=""
        send={vi.fn()}
      />,
    );
  expect(card(task)).toContain("Approve &amp; start");
  expect(card(task)).toContain('dir="ltr">A.kt');
  expect(
    card({ ...task, state: "awaiting_answers", questions: ["ما اللغة؟"] }),
  ).toContain("ما اللغة؟");
  expect(card({ ...task, state: "blocked" })).toContain("Include my edits");
});
it("never executes markup in approval text", () => {
  const html = renderToStaticMarkup(
    <GuardCard
      approval={{ action: "<script>1</script>" } as Approval}
      send={vi.fn()}
    />,
  );
  expect(html).toContain("&lt;script&gt;");
  expect(html).toContain("Allow once");
});
it("uses live role data and marks the active handoff", () => {
  const state = {
    roles: [
      { role: "lead", provider: "claude", active: false },
      { role: "planner", provider: "codex", active: true },
    ],
  } as State;
  const html = renderToStaticMarkup(
    <Stage state={state} focus="" select={vi.fn()} />,
  );
  expect(html).toContain("Preparing plan");
  expect(html).toContain("Briefing Planner");
  expect(html).toContain("EXECUTIVE");
  expect(html).toContain("Plan this task");
  expect(html).not.toContain("Device tester");
});
