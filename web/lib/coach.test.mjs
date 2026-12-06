import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const { outputText } = ts.transpileModule(readFileSync(new URL("./nexus.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
});
const { coachNote } = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`);

test("a new coach with no matches yet says so", () => {
  assert.equal(coachNote({ matches: 0, changesPerMatch: null }, "7 Dec, 09:00 UTC"), "first recorded 7 Dec, 09:00 UTC, no matches since");
});

test("a new coach's own matches and XI changes are counted", () => {
  assert.equal(coachNote({ matches: 1, changesPerMatch: 5 }, "7 Dec"), "first recorded 7 Dec: 1 match, 5.0 XI changes a match");
  assert.equal(coachNote({ matches: 3, changesPerMatch: 1.67 }, "7 Dec"), "first recorded 7 Dec: 3 matches, 1.7 XI changes a match");
});

test("missing XI changes are left out, not shown as zero", () => {
  assert.equal(coachNote({ matches: 2, changesPerMatch: null }, "7 Dec"), "first recorded 7 Dec: 2 matches");
});
