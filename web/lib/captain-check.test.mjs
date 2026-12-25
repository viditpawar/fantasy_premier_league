import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const { outputText } = ts.transpileModule(readFileSync(new URL("./nexus.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
});
const { captainForm, matchExposure } = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`);

test("the captain chart keeps a missed week as a gap, not as zero points", () => {
  const rows = captainForm({ form: [{ gameweek: 2, points: 0 }, { gameweek: 1, points: 9 }] }, { form: [{ gameweek: 1, points: 2 }] });
  assert.deepEqual(rows, [{ gameweek: 1, first: 9, second: 2 }, { gameweek: 2, first: 0, second: null }]);
});

test("opponents share one match, the captain counts twice and shares add up to one", () => {
  const base = { predicted: 4, captain: false };
  const rows = matchExposure([
    { ...base, name: "Home", team: "AAA", fixture: "BBB (H)" },
    { ...base, name: "Away", team: "BBB", fixture: "AAA (A)" },
    { ...base, name: "Lead", team: "CCC", fixture: "DDD (A)", captain: true },
    { ...base, name: "Idle", team: "EEE", fixture: null },
  ]);
  assert.deepEqual(rows.map((r) => [r.match, r.share, r.players]), [
    ["AAA v BBB", 0.5, ["Home", "Away"]], ["DDD v CCC", 0.5, ["Lead (C)"]]]);
});

test("a player with two matches is split between them", () => {
  const rows = matchExposure([{ name: "Two", team: "AAA", fixture: "BBB (H), CCC (A)", predicted: 8, captain: false }]);
  assert.deepEqual(rows.map((r) => [r.match, r.share]), [["AAA v BBB", 0.5], ["CCC v AAA", 0.5]]);
});
