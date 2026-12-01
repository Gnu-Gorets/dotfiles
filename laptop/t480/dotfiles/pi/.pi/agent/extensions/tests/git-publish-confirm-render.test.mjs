import assert from "node:assert/strict";
import { pathToFileURL, fileURLToPath } from "node:url";
import { resolve } from "node:path";
import test from "node:test";

const dist = process.env.PI_TEST_DIST;

test("Pi preserves Bash guard and renders only publish redirect without error background", { skip: !dist && "Set PI_TEST_DIST to installed Pi dist directory" }, async () => {
  const load = (path) => import(pathToFileURL(resolve(dist, path)).href);
  const { loadExtensions } = await load("core/extensions/loader.js");
  const { withBuiltInRenderers } = await load("core/tools/renderers/index.js");
  const { ToolExecutionComponent } = await load("modes/interactive/components/tool-execution.js");
  const { initTheme, theme } = await load("modes/interactive/theme/theme.js");
  initTheme("dark");

  const path = fileURLToPath(new URL("../git-publish-confirm.ts", import.meta.url));
  const { extensions, errors } = await loadExtensions([path], process.cwd());
  assert.deepEqual(errors, []);
  const [extension] = extensions;
  const [guard] = extension.handlers.get("tool_call");
  const pr = "gh pr create --base main --head feature --title Test --body Test";
  const check = (command) => guard({ toolName: "bash", input: { command } });
  const redirect = check(pr);
  assert.equal(redirect.block, true);
  assert.match(redirect.reason, /Use git_publish/);
  assert.equal(check("git status && git commit -m Test").block, true);
  assert.equal(check("gh pr list"), undefined);
  assert.equal(extension.tools.has("bash"), false);
  const [userBash] = extension.handlers.get("user_bash");
  const { operations } = userBash({ command: pr });
  assert.deepEqual(await operations.exec(pr, process.cwd(), { onData() {} }), { exitCode: 1 });

  const [resolveRenderer] = extension.toolRenderers ?? [];
  const renderer = resolveRenderer("bash", () => withBuiltInRenderers("bash"));
  function render(command, text, isError) {
    const component = new ToolExecutionComponent("bash", "test", { command }, {}, renderer, { requestRender() {} }, process.cwd());
    component.updateResult({ content: [{ type: "text", text }], isError });
    return component.render(120).join("\n");
  }
  const bg = (color) => theme.bg(color, "sentinel").split("sentinel")[0];
  const errorBg = bg("toolErrorBg");
  const pendingBg = bg("toolPendingBg");
  assert.ok(errorBg && pendingBg && errorBg !== pendingBg);
  const blocked = render(pr, redirect.reason, true);
  assert.match(blocked, /Use git_publish/);
  assert.ok(blocked.includes(pendingBg));
  assert.ok(!blocked.includes(errorBg));
  assert.ok(render(pr, "Blocked by another guard", true).includes(errorBg));
  assert.ok(render("gh pr list", redirect.reason, true).includes(errorBg));
  assert.ok(render("exit 1", "Command exited with code 1", true).includes(errorBg));
  assert.ok(render("gh pr list", "No pull requests", false).includes(bg("toolSuccessBg")));
});
