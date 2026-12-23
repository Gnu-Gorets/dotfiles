import assert from "node:assert/strict";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { setImmediate, setTimeout as delay } from "node:timers/promises";
import test from "node:test";

test("shows active Codex quota and ignores late replies after switching", async (t) => {
  const home = mkdtempSync(join(tmpdir(), "pi-codex-limits-"));
  t.after(() => rmSync(home, { recursive: true, force: true }));
  const agentDir = join(home, ".pi", "agent");
  mkdirSync(agentDir, { recursive: true });
  writeFileSync(join(agentDir, "auth.json"), JSON.stringify({
    "openai-codex-2": { access: "token-2", accountId: "account-2" },
    "openai-codex-3": { access: "token-3", accountId: "account-3" },
  }));

  writeFileSync(join(agentDir, "multi-pass.json"), JSON.stringify({
    subscriptions: [
      { provider: "openai-codex", index: 2, label: "nx" },
      { provider: "openai-codex", index: 3, label: "personal" },
    ],
  }));

  const env = { ...process.env };
  t.after(() => {
    for (const name of ["HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "AGTERM_WINDOW_ID", "AGTERM_SOCKET", "PATH", "PANEL_FIXTURE"]) {
      if (env[name] === undefined) delete process.env[name];
      else process.env[name] = env[name];
    }
  });
  const originalHome = process.env.HOME;
  const cacheHome = join(home, "cache");
  const configHome = join(home, "config");
  const stateHome = join(home, "state");
  process.env.HOME = home;
  process.env.XDG_CACHE_HOME = cacheHome;
  process.env.XDG_CONFIG_HOME = configHome;
  process.env.XDG_STATE_HOME = stateHome;
  delete process.env.AGTERM_SOCKET;
  const { default: codexLimits, refreshLimitsPanel, renderLimitsPanel, countNeedsYou } = await import("../codex-limits.ts").finally(() => {
    if (originalHome === undefined) delete process.env.HOME;
    else process.env.HOME = originalHome;
  });
  const requests = [];
  t.mock.method(globalThis, "fetch", (_url, { headers }) => new Promise((resolve) => {
    requests.push({ headers, reply: (used, seconds) => resolve(Response.json({
      rate_limit: { primary_window: { used_percent: used, limit_window_seconds: seconds } },
    })) });
  }));

  const handlers = new Map();
  codexLimits({ on: (name, handler) => handlers.set(name, handler) });
  const statuses = [];
  const ctx = {
    hasUI: true,
    model: { provider: "openai-codex-2" },
    ui: { setStatus: (_key, value) => statuses.push(value), theme: { fg: (_color, text) => text } },
  };
  const select = (provider) => {
    const previousModel = ctx.model;
    ctx.model = { provider };
    handlers.get("model_select")({ model: ctx.model, previousModel }, ctx);
  };

  handlers.get("session_start")({}, ctx);
  try {
    assert.equal(requests[0].headers.Authorization, "Bearer token-2");
    select("openai-codex-3");
    assert.equal(requests[1].headers.Authorization, "Bearer token-3");
    assert.equal(requests[1].headers["ChatGPT-Account-ID"], "account-3");

    requests[1].reply(60, 7 * 86400);
    await setImmediate();
    assert.equal(statuses.at(-1), "codex (personal): 1w 40%");
    requests[0].reply(25, 5 * 3600);
    await setImmediate();
    assert.equal(statuses.at(-1), "codex (personal): 1w 40%");

    select("openai-codex-2");
    assert.equal(statuses.at(-1), undefined);
    requests[2].reply(25, 5 * 3600);
    await setImmediate();
    assert.equal(statuses.at(-1), "codex (nx): 5h 75%");

    select("openai-codex");
    await setImmediate();
    assert.equal(statuses.at(-1), "codex: —");
    select("anthropic");
    assert.equal(statuses.at(-1), undefined);
    assert.equal(requests.length, 3);
  } finally {
    handlers.get("session_shutdown")();
  }

  t.mock.restoreAll();
  await t.test("counts blocked and only completed sessions not selected since completion", () => {
    assert.deepEqual(countNeedsYou([
      { workspaces: [{ sessions: [
        { id: "blocked", status: "blocked", active: false },
        { id: "unseen", status: "completed", active: false, statusChangedAt: 20, lastSelectedAt: 10 },
        { id: "never-selected", status: "completed", active: false, statusChangedAt: 20 },
        { id: "seen", status: "completed", active: false, statusChangedAt: 20, lastSelectedAt: 21 },
        { id: "current", status: "completed", active: true, statusChangedAt: 20, lastSelectedAt: 10 },
        { id: "unknown-time", status: "completed", active: false, lastSelectedAt: 10 },
        { id: "working", status: "active", active: false, statusChangedAt: 30 },
        { id: "idle", active: false },
      ] }] },
      { workspaces: [{ sessions: [
        { id: "blocked", status: "blocked", active: false },
        { id: "other-unseen", status: "completed", active: false, statusChangedAt: 30, lastSelectedAt: null },
      ] }] },
    ]), { blocked: 1, completed: 3 });
    assert.deepEqual(countNeedsYou([]), { blocked: 0, completed: 0 });
  });

  await t.test("shows weekly pace and budget through local midnight", async (t) => {
    const now = new Date(2026, 11, 23, 21);
    const current = now.getTime() / 1000;
    const hour = 3600;
    const week = 168 * hour;
    let used = 56;
    let reset = current + 75 * hour;
    t.mock.method(globalThis, "fetch", async (_url, { headers }) => {
      if (headers.Authorization === "Bearer token-3") return new Response(null, { status: 503 });
      return Response.json({ rate_limit: {
        primary_window: { used_percent: 33, limit_window_seconds: 5 * hour, reset_at: current + hour },
        secondary_window: { used_percent: used, limit_window_seconds: week, reset_at: reset },
      } });
    });
    const html = await renderLimitsPanel(now);
    assert.match(html, /<span>WEEKLY<\/span><span>5H<\/span><span>7D<\/span><span>RESETS<\/span>/);
    assert.match(html, /<strong>nx<\/strong><div class="bar"[^>]*Daily limit: 57\.1%.*Remaining until midnight: 1\.1 pp.*<span class="pace" style="--pace:57\.142857142857146%".*<span title="↻1h 0m">33%<\/span><span>56%<\/span><span title="↻3d 3h 0m">3d3h<\/span>/);
    assert.doesNotMatch(html.match(/<strong>nx<\/strong><div class="bar[^>]*>/)[0], /over/);
    assert.match(html, /<strong>personal<\/strong><span><\/span><span title="">—<\/span><span>—<\/span><span title="">—<\/span>/);

    used = 58;
    assert.match(await renderLimitsPanel(now), /class="bar over".*Daily limit: 57\.1%/);
    used = 0;
    assert.match(await renderLimitsPanel(now), /class="bar".*aria-valuenow="0".*class="pace"/);
    used = 50;
    reset = current + week / 2;
    assert.match(await renderLimitsPanel(now), /class="bar".*Daily limit: 51\.8%.*--pace:51\.785714285714285%/);
    used = 51.785714285714285;
    assert.match(await renderLimitsPanel(now), /class="bar"[^>]*Daily limit: 51\.8%/);
    assert.doesNotMatch((await renderLimitsPanel(now)).match(/<strong>nx<\/strong><div class="bar[^>]*>/)[0], /over/);
    reset = current + hour;
    assert.match(await renderLimitsPanel(now), /Daily limit: 100\.0%.*Remaining until reset: 48\.2 pp/);
    reset = current + week;
    assert.match(await renderLimitsPanel(now), /Daily limit: 1\.8%.*--pace:1\.7857142857142858%/);
    for (reset of [undefined, current, current - hour, current + week + hour]) {
      assert.doesNotMatch(await renderLimitsPanel(now), /class="pace"|Remaining until/);
    }
  });

  await t.test("restores cached limits and refreshes only its own sidebar panel", async (t) => {
    let used = 25;
    let actionsAtFetch;
    let panelFetches = 0;
    t.mock.method(globalThis, "fetch", async (_url, { headers }) => {
      panelFetches++;
      actionsAtFetch = actions();
      if (headers.Authorization === "Bearer token-3") return new Response(null, { status: 503 });
      return Response.json({ rate_limit: {
        primary_window: { used_percent: used, limit_window_seconds: 5 * 3600 },
        secondary_window: { used_percent: 60, limit_window_seconds: 7 * 86400 },
      } });
    });
    const fixture = join(home, "panel-fixture");
    const log = join(home, "commands.jsonl");
    process.env.PATH = `${home}:${env.PATH}`;
    process.env.PANEL_FIXTURE = fixture;
    process.env.AGTERM_SOCKET = join(home, "fake.sock");
    const window = "12345678-1234-1234-1234-123456789abc";
    const legacyConfigDir = join(configHome, "agterm", "chatgpt-usage");
    const panelDir = join(stateHome, "pi-codex-limits");
    const panelTitle = "Limits and attention";
    process.env.AGTERM_WINDOW_ID = window;
    writeFileSync(join(home, "agtermctl"), `#!${process.execPath}
const fs = require('node:fs');
const { randomUUID } = require('node:crypto');
const args = process.argv.slice(2);
fs.appendFileSync(${JSON.stringify(log)}, JSON.stringify(args) + '\\n');
const file = process.env.PANEL_FIXTURE;
const states = JSON.parse(fs.readFileSync(file, 'utf8'));
if (args[2] === 'open') states.splice(0, states.length, { id: randomUUID(), file: args[4], state: 'loaded' });
if (args[2] === 'collapse') states[0].collapsed = true;
const panel = states.length > 1 && args[0] === 'tree' ? states.shift() : states[0];
fs.writeFileSync(file, JSON.stringify(states));
if (panel === false) process.exit(1);
console.log(JSON.stringify({ok:true,result:{pageID:panel?.id,tree:{sidebarPanel:panel}}}));
`, { mode: 0o700 });
    const commands = () => readFileSync(log, "utf8").trim().split("\n").filter(Boolean).map(JSON.parse);
    const actions = () => commands().filter(([verb]) => verb === "sidebar").map((args) => args[2]);
    const setPanels = (...states) => {
      writeFileSync(log, "");
      writeFileSync(fixture, JSON.stringify(states));
    };
    const update = () => refreshLimitsPanel(() => true, async () => {});
    const refresh = async (...states) => { setPanels(...states); await update(); };
    await refresh({ file: "/unrelated.html" });
    assert.deepEqual(commands().map(([verb]) => verb), ["tree"]);

    const oldFile = join(legacyConfigDir, "panel.html");
    await refresh({ file: oldFile, collapsed: true });
    assert.deepEqual(actions(), ["open", "collapse"]);
    const file = commands().find((args) => args[2] === "open")[4];
    assert.equal(file, join(panelDir, window, panelTitle));
    const html = readFileSync(file, "utf8");
    assert.match(html, /<strong>nx<\/strong>.*<span title="">25%<\/span><span>60%<\/span>.*<strong>personal<\/strong>.*—/s);
    assert.match(html, /Needs you.*Blocked.*needs-blocked.*Done, not seen.*needs-completed.*window\.list/s);
    assert.match(html, /hourCycle: "h23"/);
    assert.match(html, /agterm\.request\("tree", \{ args: \{ window: window\.id \} \}\)/);
    assert.match(html, /setInterval\(refreshNeedsYou, 30000\)/);
    assert.doesNotMatch(html, /token-[23]|account-[23]/);

    const current = () => JSON.parse(readFileSync(fixture, "utf8"))[0];
    const seen = () => JSON.parse(readFileSync(join(dirname(file), "page.json"), "utf8"));
    const expire = () => writeFileSync(join(dirname(file), "page.json"), JSON.stringify({ ...seen(), checkedAt: 0 }));
    assert.equal(seen().id, current().id);
    assert.equal(seen().javascript, true);
    assert.ok(commands().find((args) => args[2] === "open").includes("--js"));
    const loaded = current();
    const initialFetches = panelFetches;
    await refresh(false, loaded);
    assert.deepEqual(actions(), []);
    assert.equal(panelFetches, initialFetches);

    setPanels({ ...loaded, id: "restored", height: 140 });
    await Promise.all([update(), update()]);
    assert.deepEqual(actionsAtFetch, ["open", "collapse"]);
    assert.deepEqual(actions(), ["open", "collapse"]);
    assert.equal(panelFetches, initialFetches + 2);
    const reopen = commands().find((args) => args[2] === "open");
    assert.deepEqual(reopen.slice(3, 7), ["--html", file, "--height", "140"]);
    const recovered = current();
    assert.notEqual(recovered.id, "restored");
    assert.equal(seen().id, recovered.id);
    await refresh(recovered);
    assert.deepEqual(actions(), []);
    assert.equal(panelFetches, initialFetches + 2);

    expire();
    await refresh(recovered, { file: "/unrelated.html" });
    assert.deepEqual(actions(), []);

    used = 26;
    await refresh(recovered);
    assert.deepEqual(actions(), ["reload"]);
    assert.equal(seen().id, recovered.id);
    assert.match(readFileSync(file, "utf8"), /26%/);

    await refresh(null);
    assert.deepEqual(actionsAtFetch, ["open"]);
    assert.deepEqual(actions(), ["open"]);
    assert.equal(seen().id, current().id);

    const legacyCacheDir = join(cacheHome, "pi-codex-limits");
    for (const [source, root, layout, legacyWindow] of [
      ["cache", legacyCacheDir, "flat", "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"],
      ["cache", legacyCacheDir, "nested", "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"],
      ["config", legacyConfigDir, "flat", "cccccccc-cccc-cccc-cccc-cccccccccccc"],
      ["config", legacyConfigDir, "nested", "dddddddd-dddd-dddd-dddd-dddddddddddd"],
    ]) {
      await t.test(`replaces restored ${layout} ${source} panel without its HTML`, async () => {
        process.env.AGTERM_WINDOW_ID = legacyWindow;
        const foreign = { id: "foreign", file: join(legacyCacheDir, window, panelTitle), state: "loaded" };
        mkdirSync(dirname(foreign.file), { recursive: true });
        writeFileSync(foreign.file, "other window's HTML");
        const fetches = panelFetches;
        await refresh(foreign);
        assert.deepEqual(commands().map(([verb]) => verb), ["tree"]);
        assert.deepEqual(current(), foreign);
        assert.equal(panelFetches, fetches);

        const legacyFile = layout === "flat" ? join(root, `${legacyWindow}.html`) : join(root, legacyWindow, panelTitle);
        assert.equal(existsSync(legacyFile), false);
        await refresh({ id: "restored-cache", file: legacyFile, state: "loaded", height: 154, collapsed: true });
        assert.deepEqual(actions(), ["open", "collapse"]);
        assert.deepEqual(actionsAtFetch, []);
        assert.equal(panelFetches, fetches + 2);
        const newFile = join(panelDir, legacyWindow, panelTitle);
        const open = commands().find((args) => args[2] === "open");
        assert.deepEqual(open.slice(3, 7), ["--html", newFile, "--height", "154"]);
        assert.ok(open.includes("--js"));
        assert.notEqual(current().id, "restored-cache");
        assert.equal(current().collapsed, true);
        assert.match(readFileSync(newFile, "utf8"), /<strong>nx<\/strong>.*<span title="">26%<\/span><span>60%<\/span>/s);
        assert.equal(existsSync(legacyFile), false);
        assert.equal(readFileSync(foreign.file, "utf8"), "other window's HTML");
      });
    }

    assert.equal(existsSync(legacyConfigDir), false);

    await t.test("refreshes a recently checked panel on provider switch", async () => {
      process.env.AGTERM_WINDOW_ID = window;
      await refresh(null);
      const before = seen();
      const socket = process.env.AGTERM_SOCKET;
      delete process.env.AGTERM_SOCKET;
      handlers.get("session_start")({}, ctx);
      try {
        await setImmediate();
        process.env.AGTERM_SOCKET = socket;
        setPanels(current());
        used = 27;
        select("openai-codex-2");
        for (let attempt = 0; attempt < 100 && seen().checkedAt === before.checkedAt; attempt++) {
          await delay(20);
        }
        assert.ok(seen().checkedAt > before.checkedAt);
        assert.deepEqual(actions(), ["reload"]);
        assert.match(readFileSync(file, "utf8"), /27%/);
      } finally {
        handlers.get("session_shutdown")();
      }
    });
  });
});
