import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const { outputText } = ts.transpileModule(readFileSync(new URL("./nexus.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
});
const { briefForDeadline, currentBrief } = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`);

test("an older brief for the open deadline is still shown, but marked stale", () => {
  const now = Date.parse("2026-12-12T02:00:00Z");
  const deadline = "2026-12-12T13:30:00Z";
  const brief = { deadline, generated_at: "2026-12-11T19:00:00Z" };          // seven hours old
  assert.equal(briefForDeadline(brief, deadline, now), true);
  assert.equal(currentBrief(brief, deadline, now), false);                   // so the page warns
  assert.equal(briefForDeadline(brief, "2026-12-19T13:30:00Z", now), false); // another deadline: never shown
  assert.equal(briefForDeadline(brief, deadline, Date.parse(deadline)), false); // deadline passed
  assert.equal(briefForDeadline({ ...brief, generated_at: "2026-12-12T03:00:00Z" }, deadline, now), false);
});
