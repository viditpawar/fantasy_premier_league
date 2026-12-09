import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const { outputText } = ts.transpileModule(readFileSync(new URL("./auth-paths.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
});
const { isPublicPath, safeNext } = await import(`data:text/javascript,${encodeURIComponent(outputText)}`);

test("only the login page is open without a session", () => {
  assert.equal(isPublicPath("/login"), true);
  for (const path of ["/", "/transfers", "/nexus/decision", "/leagues/123", "/loginx", "/players"]) {
    assert.equal(isPublicPath(path), false, path);
  }
});

test("after sign-in, only same-site paths are followed", () => {
  assert.equal(safeNext("/nexus/decision?gw=15"), "/nexus/decision?gw=15");
  for (const bad of ["https://evil.example", "//evil.example", "/\\evil.example", "", null, undefined, "/login"]) {
    assert.equal(safeNext(bad), "/", String(bad));
  }
});
