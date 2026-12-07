import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const { outputText } = ts.transpileModule(readFileSync(new URL("./nexus.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
});
const { afterAvailability, currentBrief, matchBrier, oddsPercents, rangeGeometry, scoreSources } = await import(
  `data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`
);

test("current briefs must match the open deadline and be generated within the last six hours", () => {
  const now = Date.parse("2026-12-12T12:00:00Z");
  const deadline = "2026-12-12T14:00:00Z";
  const brief = { deadline, generated_at: "2026-12-12T08:00:00Z" };
  assert.equal(currentBrief(brief, deadline, now), true);
  assert.equal(currentBrief(brief, "2026-12-12T15:00:00Z", now), false);
  assert.equal(currentBrief({ ...brief, generated_at: "2026-12-12T05:59:00Z" }, deadline, now), false);
  assert.equal(currentBrief({ ...brief, generated_at: "2026-12-12T12:01:00Z" }, deadline, now), false);
  assert.equal(currentBrief(brief, deadline, Date.parse(deadline)), false);
});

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

const extra = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`);

const claim = (source, status, extras = {}) => ({ source, status, credibility: 0.8, confirmed: true, titleKey: `${source}-${status}`,
  publishedAt: "2026-12-10T10:00:00Z", expectedReturn: null, url: `https://${source}`, quote: "q", title: "t", ...extras });

test("news claims combine across independent sources, FPL decides and contradictions are flagged", () => {
  const one = extra.combineClaims([claim("bbc", "out")]);
  const two = extra.combineClaims([claim("bbc", "out"), claim("sky", "out")]);
  assert.ok(two.confidence > one.confidence);
  const syndicated = extra.combineClaims([claim("bbc", "out", { titleKey: "same" }), claim("espn", "out", { titleKey: "same" })]);
  assert.equal(syndicated.confidence, one.confidence);
  const official = extra.combineClaims([claim("sky", "out", { publishedAt: "2026-12-11T10:00:00Z" }), claim("fpl", "doubt", { credibility: 1 })]);
  assert.equal(official.status, "doubt");
  assert.ok(official.official);
  assert.ok(extra.combineClaims([claim("bbc", "out"), claim("sky", "available")]).contradiction);
  assert.equal(extra.combineClaims([]), null);
});

test("start bands, step tones and clean sheets from a goal rate", () => {
  assert.equal(extra.startBand(0.9).label, "Nailed");
  assert.equal(extra.startBand(0.45).tone, "warning");
  assert.equal(extra.stepTone("fail"), "critical");
  assert.equal(extra.stepTone("check"), "warning");
  assert.equal(extra.stepTone("skipped"), "muted");
  assert.equal(Math.round(extra.cleanSheetFromRate(1) * 1000), 368);
});

const { emphasisParts } = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`);

test("model opinions render markdown bold without asterisks", () => {
  assert.deepEqual(emphasisParts("1. **Hold** until **1.758** is known."), [
    { text: "1. ", bold: false }, { text: "Hold", bold: true }, { text: " until ", bold: false },
    { text: "1.758", bold: true }, { text: " is known.", bold: false },
  ]);
  assert.deepEqual(emphasisParts("No markup, a * star."), [{ text: "No markup, a * star.", bold: false }]);
});

test("news evidence counts one statement or one outlet once and scores each status on its own (audit V8)", () => {
  const q = "Arteta confirmed Saka will miss the derby with a hamstring strain";
  const one = extra.combineClaims([claim("bbc", "out", { quote: q })]);
  const five = extra.combineClaims(["bbc", "sky", "espn", "mirror", "sun"].map((s) => claim(s, "out", { quote: q })));
  assert.equal(five.confidence, one.confidence);
  assert.equal(five.independentSources, 1);
  const articles = extra.combineClaims([1, 2, 3].map((i) => claim("bbc", "out", { titleKey: `a${i}`, quote: `Saka injury update number ${i}` })));
  assert.equal(articles.confidence, one.confidence);
  const contested = extra.combineClaims([claim("bbc", "out", { quote: q }), claim("sky", "available", { quote: "Saka is fit and available" })]);
  assert.equal(contested.scores.out, one.confidence);
  assert.ok(contested.contradiction);
  assert.ok(extra.combineClaims([claim("bbc", "doubt"), claim("sky", "available")]).contradiction);
  const resolved = extra.combineClaims([claim("bbc", "out", { confirmed: false, publishedAt: "2026-12-08T10:00:00Z" }),
    claim("club", "available", { quote: "Arteta confirmed Saka is fit", publishedAt: "2026-12-11T10:00:00Z" })]);
  assert.equal(resolved.status, "available");
  assert.ok(!resolved.contradiction);
  const flagged = extra.combineClaims([claim("fpl", "available", { credibility: 1, publishedAt: "2026-12-09T10:00:00Z" }),
    claim("bbc", "out", { quote: q, publishedAt: "2026-12-11T10:00:00Z" })]);
  assert.equal(flagged.status, "available");
  assert.equal(flagged.newerThanOfficial.status, "out");
  assert.equal(extra.foldText("Ødegaard's KNEE—Ołuwa"), "odegaard s knee oluwa");
});
