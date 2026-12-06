import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const { outputText } = ts.transpileModule(readFileSync(new URL("./nexus.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
});
const { afterAvailability, matchBrier, oddsPercents, rangeGeometry, scoreSources } = await import(
  `data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`
);

test("match odds always show whole percentages that add up to 100", () => {
  assert.deepEqual(oddsPercents(0.456, 0.27, 0.274), [46, 27, 27]);
  assert.deepEqual(oddsPercents(1 / 3, 1 / 3, 1 / 3), [34, 33, 33]);
  for (const [h, d, a] of [[0.501, 0.248, 0.251], [0.1, 0.2, 0.7], [0.999, 0, 0.001]]) {
    assert.equal(oddsPercents(h, d, a).reduce((s, v) => s + v, 0), 100);
  }
});

test("a points range stays on its axis and never disappears", () => {
  assert.deepEqual(rangeGeometry(2, 5, 12, 20), { left: 10, width: 50, marker: 25 });
  const clipped = rangeGeometry(-1, 30, 40, 20);
  assert.equal(clipped.left, 0);
  assert.equal(clipped.marker, 100);
  assert.equal(rangeGeometry(3, 3, 3, 20).width, 1.5);
});

test("availability scales a forecast unless the source already includes it", () => {
  assert.equal(afterAvailability(6, 0.5), 3);
  assert.equal(afterAvailability(6, null), 6);
  assert.equal(afterAvailability(null, 0.5), null);
});

test("sources are scored on error, bias and what their top picks actually scored", () => {
  const rows = [
    { source: "learned", gameweek: 15, playerCode: 1, predicted: 6, actual: 2 },
    { source: "learned", gameweek: 15, playerCode: 2, predicted: 2, actual: 10 },
    { source: "nexus", gameweek: 15, playerCode: 1, predicted: 3, actual: 2 },
    { source: "nexus", gameweek: 15, playerCode: 2, predicted: 5, actual: 10 },
  ];
  const [nexus, learned] = scoreSources(rows, 1);
  assert.equal(nexus.source, "nexus");
  assert.equal(nexus.mae, 3);
  assert.equal(nexus.bias, -2);
  assert.equal(nexus.topAverage, 10);
  assert.equal(learned.mae, 6);
  assert.equal(learned.topAverage, 2);
});

test("the match model is compared with a flat one-third forecast", () => {
  const result = matchBrier([
    { pHome: 0.6, pDraw: 0.25, pAway: 0.15, homeGoals: 1.8, awayGoals: 0.9, result: "H" },
    { pHome: 0.2, pDraw: 0.3, pAway: 0.5, homeGoals: 0.9, awayGoals: 1.5, result: "A" },
  ]);
  assert.equal(result.matches, 2);
  assert.ok(Math.abs(result.flat - 2 / 3) < 1e-12);
  assert.ok(result.model < result.flat);
  assert.equal(matchBrier([]), null);
});
