import type {
  ExtensionAPI,
  ExtensionContext,
} from "@earendil-works/pi-coding-agent";
import { execFile as exec, spawn } from "node:child_process";
import { readFileSync, watch, type FSWatcher } from "node:fs";
import { mkdir, open as openFile, readFile, rename, unlink, writeFile } from "node:fs/promises";
import { setTimeout as delay } from "node:timers/promises";
import { randomUUID } from "node:crypto";
import { promisify } from "node:util";
import { homedir } from "node:os";
import { isAbsolute, join } from "node:path";

const AGENT_DIR = join(homedir(), ".pi", "agent");
const AUTH_PATH = join(AGENT_DIR, "auth.json");
const MULTI_PASS_PATH = join(AGENT_DIR, "multi-pass.json");
const USAGE_URL = "https://chatgpt.com/backend-api/wham/usage";
const REFRESH_MS = 5 * 60_000;
const PANEL_TITLE = "Limits and attention";
const stateHome = process.env.XDG_STATE_HOME || "";
const PANEL_DIR = join(isAbsolute(stateHome) ? stateHome : join(homedir(), ".local", "state"), "pi-codex-limits");
const LEGACY_CONFIG_PANEL_DIR = join(process.env.XDG_CONFIG_HOME || join(homedir(), ".config"), "agterm", "chatgpt-usage");
const LEGACY_CACHE_PANEL_DIR = join(process.env.XDG_CACHE_HOME || join(homedir(), ".cache"), "pi-codex-limits");
const execFile = promisify(exec);

type Window = {
  used_percent?: number;
  reset_at?: number;
  limit_window_seconds?: number;
};

type Usage = {
  rate_limit?: {
    primary_window?: Window | null;
    secondary_window?: Window | null;
  };
};

function readAuth(provider: string): { access: string; accountId?: string } | undefined {
  try {
    const auth = JSON.parse(readFileSync(AUTH_PATH, "utf8"))[provider];
    return auth?.access
      ? { access: auth.access, accountId: auth.accountId }
      : undefined;
  } catch {
    return undefined;
  }
}

function readLabel(provider: string): string | undefined {
  try {
    const { subscriptions } = JSON.parse(readFileSync(MULTI_PASS_PATH, "utf8"));
    const entry = subscriptions?.find(
      (sub: { provider?: string; index?: number } | null) =>
        sub && `${sub.provider}-${sub.index}` === provider,
    );
    return typeof entry?.label === "string" ? entry.label.trim() : undefined;
  } catch {
    return undefined;
  }
}

function duration(seconds = 0): string {
  if (seconds <= 6 * 3600) return "5h";
  if (seconds <= 8 * 86400) return "1w";
  return `${Math.round(seconds / 3600)}h`;
}

function countdown(resetAt?: number, now = Date.now(), compact = false): string {
  if (!resetAt || !Number.isFinite(resetAt)) return "";
  const minutes = Math.max(0, Math.ceil((resetAt - now / 1000) / 60));
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor((minutes % 1440) / 60);
  const rest = minutes % 60;
  if (compact) return days ? `${days}d${hours}h` : hours ? `${hours}h${rest}m` : `${rest}m`;
  return days
    ? `↻${days}d ${hours}h ${rest}m`
    : hours
      ? `↻${hours}h ${rest}m`
      : `↻${rest}m`;
}

async function readWindows(provider: string): Promise<Window[] | undefined> {
  const auth = readAuth(provider);
  if (!auth) return [];
  try {
    const headers: Record<string, string> = {
      Authorization: `Bearer ${auth.access}`,
      "User-Agent": "pi-codex-limits/1.0",
    };
    if (auth.accountId) headers["ChatGPT-Account-ID"] = auth.accountId;
    const response = await fetch(USAGE_URL, { headers, signal: AbortSignal.timeout(10_000) });
    if (!response.ok) return undefined;
    const usage = (await response.json()) as Usage;
    return [
      usage.rate_limit?.primary_window,
      usage.rate_limit?.secondary_window,
    ]
      .filter((window): window is Window => Boolean(window))
      .sort(
        (a, b) => (a.limit_window_seconds ?? 0) - (b.limit_window_seconds ?? 0),
      );
  } catch {
    return undefined;
  }
}

async function readUsage(provider: string): Promise<string> {
  const windows = await readWindows(provider);
  if (!windows) return "?";
  return windows.map((window) =>
    `${duration(window.limit_window_seconds)} ${Math.max(0, 100 - (window.used_percent ?? 0))}%${countdown(window.reset_at)}`,
  ).join(" · ") || "—";
}

function panelProviders(): Map<string, string> {
  const providers = new Map<string, string>();
  try {
    const { subscriptions } = JSON.parse(readFileSync(MULTI_PASS_PATH, "utf8"));
    for (const sub of subscriptions) {
      const label = typeof sub?.label === "string" ? sub.label.trim() : "";
      if (sub?.provider === "openai-codex" && Number.isInteger(sub.index) && ["nx", "personal"].includes(label)) {
        providers.set(label, `${sub.provider}-${sub.index}`);
      }
    }
  } catch {
    // Display unavailable rows if account configuration cannot be read.
  }
  return providers;
}

function usedPercent(quota?: Window): number | undefined {
  const used = quota?.used_percent;
  if (typeof used === "number" && Number.isFinite(used)) return Math.max(0, Math.min(100, used));
}

function weeklyBar(quota: Window | undefined, used: number | undefined, now: Date): string {
  if (used === undefined) return "<span></span>";
  const reset = quota?.reset_at ?? NaN;
  const seconds = quota?.limit_window_seconds ?? NaN;
  const current = now.getTime() / 1000;
  const start = reset - seconds;
  let marker = "";
  let over = false;
  let detail = `Weekly use: ${Math.round(used)}%`;
  if (Number.isFinite(reset) && Number.isFinite(seconds) && seconds > 0 && start <= current && current < reset) {
    const midnight = new Date(now);
    midnight.setHours(24, 0, 0, 0);
    const end = Math.min(reset, midnight.getTime() / 1000);
    const limit = 100 * (end - start) / seconds;
    const remaining = Math.max(0, limit - used);
    over = used > limit;
    detail += ` · Daily limit: ${limit.toFixed(1)}%${over ? " (ahead)" : ""} · Remaining until ${end === reset ? "reset" : "midnight"}: ${remaining.toFixed(1)} pp`;
    marker = `<span class="pace" style="--pace:${limit}%" aria-hidden="true"></span>`;
  }
  return `<div class="bar${over ? " over" : ""}" style="--used:${used}%" title="${detail}" role="progressbar" aria-valuenow="${used}" aria-valuetext="${detail}" aria-label="Weekly use">${marker}</div>`;
}

export function countNeedsYou(trees: Array<{ workspaces?: Array<{ sessions?: Array<{
  id: string;
  status?: string;
  active?: boolean;
  statusChangedAt?: number | null;
  lastSelectedAt?: number | null;
}> }> }>) {
  const seen = new Set<string>();
  let blocked = 0;
  let completed = 0;
  for (const tree of trees) {
    for (const workspace of tree.workspaces ?? []) {
      for (const session of workspace.sessions ?? []) {
        if (seen.has(session.id)) continue;
        seen.add(session.id);
        if (session.status === "blocked") blocked++;
        const changedAt = session.statusChangedAt;
        const selectedAt = session.lastSelectedAt;
        if (session.status === "completed" && session.active === false &&
          typeof changedAt === "number" && Number.isFinite(changedAt) &&
          (selectedAt == null || (typeof selectedAt === "number" && Number.isFinite(selectedAt) && selectedAt < changedAt))) {
          completed++;
        }
      }
    }
  }
  return { blocked, completed };
}

export async function renderLimitsPanel(now = new Date()): Promise<string> {
  const providers = panelProviders();
  const rows = await Promise.all(["nx", "personal"].map(async (label) => {
    const provider = providers.get(label);
    const windows = provider ? await readWindows(provider) : undefined;
    const weekly = windows?.find((entry) => duration(entry.limit_window_seconds) === "1w");
    const short = windows?.find((entry) => duration(entry.limit_window_seconds) === "5h");
    const used = usedPercent(weekly);
    const shortUsed = usedPercent(short);
    const shortReset = countdown(short?.reset_at, now.getTime());
    const reset = countdown(weekly?.reset_at, now.getTime());
    const compact = countdown(weekly?.reset_at, now.getTime(), true);
    return `<div class="row"><strong>${label}</strong>${weeklyBar(weekly, used, now)}<span title="${shortReset}">${shortUsed === undefined ? "—" : `${Math.round(shortUsed)}%`}</span><span>${used === undefined ? "—" : `${Math.round(used)}%`}</span><span title="${reset}">${compact || "—"}</span></div>`;
  }));
  return `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>${PANEL_TITLE}</title>
<style>
body { margin: 0; padding: 6px 8px; color: var(--agterm-fg, #ddd); font: 12px monospace; }
.row { display: grid; grid-template-columns: 8ch minmax(0, 1fr) 4ch 4ch 6ch; gap: 5px; align-items: center; text-align: right; min-height: 20px; }
.row > :first-child { text-align: left; }
.head, .row > :last-child { opacity: .75; font-size: 11px; white-space: nowrap; }
.head { grid-template-columns: 1fr 4ch 4ch 6ch; font-size: inherit; }
.head > span { font-size: 11px; }
.bar { position: relative; height: 6px; border-radius: 3px; --fill: #a6c961;
  background: repeating-linear-gradient(90deg, transparent 0 calc(100% / 7 - 1px), #2229 calc(100% / 7 - 1px) calc(100% / 7)), linear-gradient(90deg, var(--fill) var(--used), #7775 var(--used)); }
.bar.over { --fill: #efb371; }
.pace { position: absolute; left: clamp(1px, var(--pace), calc(100% - 1px)); top: -3px; width: 2px; height: 12px; transform: translateX(-50%); border-radius: 1px; background: currentColor; }

.needs { border-top: 1px solid #7776; margin-top: 5px; padding-top: 4px; }
.needs-head, .need-row { display: flex; justify-content: space-between; align-items: center; min-height: 19px; }
.needs-head { color: #999; }
.needs-head time { letter-spacing: 0; font-size: 11px; }
.need-row strong { font-weight: 400; }
</style><div class="row head"><span>WEEKLY</span><span>5H</span><span>7D</span><span>RESETS</span></div>${rows.join("")}<section class="needs"><div class="needs-head"><strong>Needs you</strong><time id="needs-time"></time></div><div class="need-row"><span>Blocked</span><strong id="needs-blocked">—</strong></div><div class="need-row"><span>Done, not seen</span><strong id="needs-completed">—</strong></div></section><script>
${countNeedsYou.toString()}
let needsBusy = false;
async function refreshNeedsYou() {
  document.getElementById("needs-time").textContent = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  if (needsBusy) return;
  needsBusy = true;
  try {
    const { windows } = await agterm.request("window.list");
    const open = (windows ?? []).filter(window => window.open);
    const replies = await Promise.all(open.map(window => agterm.request("tree", { args: { window: window.id } })));
    const { blocked, completed } = countNeedsYou(replies.map(reply => reply.tree));
    document.getElementById("needs-blocked").textContent = blocked;
    document.getElementById("needs-completed").textContent = completed;
  } catch {
    document.getElementById("needs-blocked").textContent = "—";
    document.getElementById("needs-completed").textContent = "—";
  } finally {
    needsBusy = false;
  }
}
refreshNeedsYou();
setInterval(refreshNeedsYou, 30000);
</script>`;
}

export async function refreshLimitsPanel(
  active: () => boolean = () => true,
  pause: () => Promise<void> = () => delay(500),
  force = false,
): Promise<void> {
  const window = process.env.AGTERM_WINDOW_ID;
  const socket = process.env.AGTERM_SOCKET;
  if (!window || !/^[0-9a-f-]{36}$/i.test(window) || !socket) return;
  const directory = join(PANEL_DIR, window);
  await mkdir(directory, { recursive: true, mode: 0o700 });
  const lock = await openFile(join(directory, "refresh.lock"), "a", 0o600);
  try {
    // flock locks our inherited file description until Pi closes it.
    const code = await new Promise<number | null>((resolve, reject) => {
      const child = spawn("flock", ["-n", "-E", "75", "3"], { stdio: ["ignore", "ignore", "ignore", lock.fd] });
      child.once("error", reject);
      child.once("exit", resolve);
    });
    if (code === 75) return;
    if (code !== 0) throw new Error("Cannot lock agterm limits panel");
    await updateLimitsPanel(window, socket, directory, active, pause, force);
  } finally {
    await lock.close();
  }
}

async function updateLimitsPanel(window: string, socket: string, directory: string,
  active: () => boolean, pause: () => Promise<void>, force: boolean): Promise<void> {
  const marker = join(directory, "page.json");
  const previous = await readFile(marker, "utf8").then((text) => JSON.parse(text)).catch(() => null) as
    { id: string; checkedAt: number; javascript?: boolean } | null;
  // agterm shows the basename before WebKit supplies the document title.
  const file = join(directory, PANEL_TITLE);
  const ownedFiles = new Set([
    file, join(LEGACY_CONFIG_PANEL_DIR, "panel.html"),
    // Match old registrations without reading their files.
    ...[LEGACY_CONFIG_PANEL_DIR, LEGACY_CACHE_PANEL_DIR].flatMap((root) => [
      join(root, `${window}.html`), join(root, window, PANEL_TITLE),
    ]),
  ]);
  const ctl = async (...args: string[]) => {
    const { stdout } = await execFile("agtermctl", [...args, "--window", window, "--socket", socket, "--json"], { timeout: 3000 });
    const reply = JSON.parse(stdout);
    if (!reply.ok) throw new Error("agterm panel command failed");
    return reply.result;
  };
  type Panel = { id: string; file: string; state?: string; height?: number; collapsed?: boolean };
  const inspect = async () => (await ctl("tree")).tree.sidebarPanel as Panel | undefined;
  const foreign = (panel?: Panel) => panel && !ownedFiles.has(panel.file);
  const waitForPanel = async (predicate: (panel?: Panel) => boolean) => {
    for (let attempt = 0; active(); attempt++) {
      try {
        const panel = await inspect();
        if (predicate(panel) || attempt === 16) return { panel };
      } catch (error) {
        if (attempt === 16) throw error;
      }
      await pause();
    }
  };
  const open = async (panel?: Panel) => {
    const { pageID } = await ctl("sidebar", "panel", "open", "--html", file, "--height", String(panel?.height ?? 180), "--js");
    if (panel?.collapsed && (await inspect())?.id === pageID) await ctl("sidebar", "panel", "collapse");
    return pageID as string;
  };
  const settled = (panel?: Panel) => panel?.file !== file || panel.state !== "loading";
  const cached = await readFile(file, "utf8").catch(() => undefined);
  const initial = await waitForPanel(() => true);
  if (!initial || !active() || foreign(initial.panel)) return;
  const existing = initial.panel;
  const known = previous?.javascript === true && existing?.file === file && existing.state === "loaded" && existing.id === previous.id;
  const checkedAt = Date.now();
  if (!force && cached && known && checkedAt - previous.checkedAt < REFRESH_MS) return;
  // A restored GTK page can report loaded without painting. Replace it once per new page ID.
  let expected = cached && !known ? await open(existing) : existing?.id;

  const html = await renderLimitsPanel();
  if (!active()) return;
  const current = await waitForPanel(settled);
  if (!current || !active() || foreign(current.panel)) return;
  const panel = current.panel;
  if (expected && expected !== panel?.id) return;
  if (html !== cached) {
    const temp = `${file}.${randomUUID()}`;
    try {
      await writeFile(temp, html, { mode: 0o600 });
      await rename(temp, file);
    } finally {
      await unlink(temp).catch(() => {});
    }
  }
  if (!active()) return;
  if (panel?.file !== file || panel.state !== "loaded") {
    expected = await open(panel);
  } else if (html !== cached) {
    await ctl("sidebar", "panel", "reload");
  }
  const loaded = (await waitForPanel(settled))?.panel;
  if (expected && loaded?.id === expected && loaded.file === file && loaded.state === "loaded") {
    await writeFile(marker, JSON.stringify({ id: expected, checkedAt, javascript: true }), { mode: 0o600 });
  }
}

export default function codexLimitsExtension(pi: ExtensionAPI): void {
  let timer: ReturnType<typeof setInterval> | undefined;
  let panelTimer: ReturnType<typeof setInterval> | undefined;
  let refreshTimer: ReturnType<typeof setTimeout> | undefined;
  let watcher: FSWatcher | undefined;
  let currentCtx: ExtensionContext | undefined;
  let refreshId = 0;
  let panelPending = false;
  let panelQueued = false;

  const refreshPanel = (force = false): void => {
    if (!currentCtx) return;
    if (panelPending) {
      panelQueued ||= force;
      return;
    }
    panelPending = true;
    void refreshLimitsPanel(() => currentCtx !== undefined, undefined, force)
      .catch(() => {})
      .finally(() => {
        panelPending = false;
        if (panelQueued) {
          panelQueued = false;
          refreshPanel(true);
        }
      });
  };

  const refresh = async (): Promise<void> => {
    const ctx = currentCtx;
    const provider = ctx?.model?.provider;
    if (!ctx || !provider || !/^openai-codex(?:-\d+)?$/.test(provider)) return;
    const id = ++refreshId;
    const status = await readUsage(provider);
    if (id === refreshId) {
      const label = readLabel(provider);
      const name = label ? `codex (${label})` : "codex";
      ctx.ui.setStatus("codex-limits", ctx.ui.theme.fg("muted", `${name}: ${status}`));
    }
  };

  const refreshAll = (): void => {
    void refresh();
    refreshPanel(true);
  };

  pi.on("session_start", (_event, ctx) => {
    if (!ctx.hasUI) return;
    currentCtx = ctx;
    refreshAll();
    timer = setInterval(refreshAll, REFRESH_MS);
    panelTimer = setInterval(refreshPanel, 30_000);
    watcher = watch(AUTH_PATH, () => {
      clearTimeout(refreshTimer);
      refreshTimer = setTimeout(refreshAll, 100);
    });
  });

  pi.on("model_select", ({ model, previousModel }, ctx) => {
    if (!currentCtx || model.provider === previousModel?.provider) return;
    ++refreshId;
    currentCtx = ctx;
    ctx.ui.setStatus("codex-limits", undefined);
    refreshAll();
  });

  pi.on("session_shutdown", () => {
    ++refreshId;
    if (timer) clearInterval(timer);
    if (panelTimer) clearInterval(panelTimer);
    if (watcher) watcher.close();
    clearTimeout(refreshTimer);
    timer = undefined;
    panelTimer = undefined;
    watcher = undefined;
    currentCtx = undefined;
    panelQueued = false;
  });
}
