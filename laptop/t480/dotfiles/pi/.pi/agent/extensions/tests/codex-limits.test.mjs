import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setImmediate } from "node:timers/promises";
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

  const originalHome = process.env.HOME;
  process.env.HOME = home;
  const { default: codexLimits } = await import("../codex-limits.ts").finally(() => {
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
});
