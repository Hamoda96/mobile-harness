import { invoke, isTauri } from "@tauri-apps/api/core";
import type { Run } from "./types";

export const native = isTauri();
let base = "",
  token = "";
export async function connect() {
  if (native) {
    const info = await invoke<{ url: string; token: string }>("backend");
    if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(info.url))
      throw Error("Invalid server address");
    base = info.url;
    token = info.token;
  } else {
    token = location.hash.slice(1) || sessionStorage.getItem("office") || "";
    history.replaceState(null, "", location.pathname);
    sessionStorage.setItem("office", token);
  }
}
export async function request(
  path: string,
  data?: object,
  options: RequestInit = {},
) {
  const res = await fetch(base + "/api/projects" + path, {
    method: data ? "POST" : "GET",
    ...options,
    redirect: "error",
    credentials: "omit",
    headers: {
      Authorization: "Bearer " + token,
      ...(data ? { "Content-Type": "application/json" } : {}),
    },
    body: data ? JSON.stringify(data) : undefined,
  });
  if (!res.ok) throw Error((await res.json()).error || res.statusText);
  return res;
}
export async function api<T>(
  path: string,
  data?: object,
  options?: RequestInit,
): Promise<T> {
  return (await request(path, data, options)).json();
}
export function parseFrame(frame: string) {
  if (!frame.startsWith("event: ")) return;
  const [event, line] = frame.split("\n");
  return { kind: event.slice(7), data: JSON.parse(line.slice(6)) };
}
export async function events(
  path: string,
  signal: AbortSignal,
  onEvent: (kind: string, data: Record<string, string>) => void,
  onLive: (live: boolean) => void,
) {
  while (!signal.aborted) {
    try {
      const stream = (await request(path + "/events", undefined, { signal }))
        .body!.pipeThrough(new TextDecoderStream())
        .getReader();
      onLive(true);
      let buffer = "";
      while (!signal.aborted) {
        const { done, value } = await stream.read();
        if (done) break;
        const frames = (buffer + value).split("\n\n");
        buffer = frames.pop()!;
        for (const raw of frames) {
          const event = parseFrame(raw);
          if (event) onEvent(event.kind, event.data);
        }
      }
    } catch {
      if (signal.aborted) return;
    }
    onLive(false);
    await new Promise((resolve) => setTimeout(resolve, 1800));
  }
}
export async function notify(title: string, body: string) {
  if (!native) return;
  const n = await import("@tauri-apps/plugin-notification");
  if (
    (await n.isPermissionGranted()) ||
    (await n.requestPermission()) === "granted"
  )
    n.sendNotification({ title, body });
}
export function aggregate(runs: Run[], by: "role" | "provider") {
  const rows: Record<
    string,
    { units: number; seconds: number; cost: number | null }
  > = Object.create(null);
  for (const r of runs) {
    const row = (rows[r[by]] ??= { units: 0, seconds: 0, cost: null });
    row.units += r.units;
    row.seconds += r.duration_s;
    if (r.cost != null) row.cost = (row.cost ?? 0) + r.cost;
  }
  return Object.entries(rows);
}

export async function confirmAction(message: string) {
  if (!native) return window.confirm(message);
  const dialog = await import("@tauri-apps/plugin-dialog");
  return dialog.confirm(message, { title: "Mobile Harness", kind: "warning" });
}
