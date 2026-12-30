import assert from "node:assert/strict";
import { readFile, readdir } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import { ESLint } from "eslint";
import ts from "typescript";

const root = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const frontend = path.join(
  root,
  "packages",
  "kor-travel-map-admin",
  "frontend",
);
const eslint = new ESLint({ cwd: frontend });
const config = await eslint.calculateConfigForFile(
  path.join(frontend, "src", "app", "page.tsx"),
);
const eslintConfigPath = path.join(frontend, "eslint.config.mjs");
const { default: eslintConfig } = await import(
  pathToFileURL(eslintConfigPath).href
);

function severity(ruleName, resolvedConfig = config) {
  const configured = resolvedConfig.rules?.[ruleName];
  return Array.isArray(configured) ? configured[0] : configured;
}

assert.equal(severity("react-hooks/rules-of-hooks"), 2);
assert.equal(severity("react-hooks/exhaustive-deps"), 1);
for (const duplicateRule of [
  "error-boundaries",
  "exhaustive-deps",
  "purity",
  "rules-of-hooks",
  "set-state-in-effect",
  "set-state-in-render",
  "static-components",
  "unsupported-syntax",
  "use-memo",
]) {
  assert.equal(
    severity(`react-x/${duplicateRule}`),
    0,
    `react-x/${duplicateRule}가 canonical React Hooks 분석기와 중복됩니다.`,
  );
}
assert.equal(severity("react-x/no-missing-key"), 2);
assert.equal(severity("import-x/no-anonymous-default-export"), 1);
assert.equal(severity("react-hooks/incompatible-library"), 1);

const incompatibleLibraryOffOverrides = eslintConfig.filter((entry) => {
  const ruleSeverity = severity("react-hooks/incompatible-library", entry);
  return ruleSeverity === "off" || ruleSeverity === 0;
});
assert.equal(
  incompatibleLibraryOffOverrides.length,
  0,
  "공용 가상 표를 사용하는 앱에는 incompatible-library 예외를 허용하지 않습니다.",
);

const scriptExtensions = new Set([
  ".cjs",
  ".cts",
  ".js",
  ".jsx",
  ".mjs",
  ".mts",
  ".ts",
  ".tsx",
]);
async function collectScriptFiles(directory) {
  const files = [];
  for (const entry of await readdir(directory, { withFileTypes: true })) {
    const entryPath = path.join(directory, entry.name);
    if (entry.isDirectory()) {
      files.push(...(await collectScriptFiles(entryPath)));
    } else if (
      entry.isFile() &&
      scriptExtensions.has(path.extname(entry.name))
    ) {
      files.push(path.resolve(entryPath));
    }
  }
  return files;
}

const frontendSourcePaths = [
  ...(await collectScriptFiles(path.join(frontend, "src"))),
  ...(await collectScriptFiles(path.join(frontend, "e2e"))),
].sort();
const expectedLintFilePaths = new Set(frontendSourcePaths);
assert.equal(
  expectedLintFilePaths.size,
  frontendSourcePaths.length,
  "frontend lint 대상 파일 경로는 중복될 수 없습니다.",
);

function functionOwner(node, parsedSource) {
  if (node.name && "text" in node.name) {
    return node.name.text;
  }
  if (
    ts.isVariableDeclaration(node.parent) &&
    ts.isIdentifier(node.parent.name)
  ) {
    return node.parent.name.text;
  }
  const position = parsedSource.getLineAndCharacterOfPosition(
    node.getStart(parsedSource),
  );
  return `<anonymous@${position.line + 1}:${position.character + 1}>`;
}

const compilerOptOutDirectives = new Set(["use no forget", "use no memo"]);

function collectCompilerOptOuts(statements) {
  const directives = [];
  for (const statement of statements) {
    if (
      !ts.isExpressionStatement(statement) ||
      !ts.isStringLiteral(statement.expression)
    ) {
      break;
    }
    if (compilerOptOutDirectives.has(statement.expression.text)) {
      directives.push(statement.expression.text);
    }
  }
  return directives;
}

function scriptKind(sourcePath) {
  if (sourcePath.endsWith(".tsx")) return ts.ScriptKind.TSX;
  if (sourcePath.endsWith(".jsx")) return ts.ScriptKind.JSX;
  if (
    sourcePath.endsWith(".js") ||
    sourcePath.endsWith(".mjs") ||
    sourcePath.endsWith(".cjs")
  ) {
    return ts.ScriptKind.JS;
  }
  return ts.ScriptKind.TS;
}

const compilerBoundaries = [];
for (const sourcePath of frontendSourcePaths) {
  const source = await readFile(sourcePath, "utf8");
  assert.equal(/from\s+["']@tanstack\/(?:react-table|react-virtual)["']/.test(source), false,
    "앱 테이블은 @kor-travel/ui/virtual-table 경계만 사용합니다.");
  const parsedSource = ts.createSourceFile(
    sourcePath,
    source,
    ts.ScriptTarget.Latest,
    true,
    scriptKind(sourcePath),
  );
  const relativePath = path
    .relative(frontend, sourcePath)
    .split(path.sep)
    .join("/");
  for (const directive of collectCompilerOptOuts(parsedSource.statements)) {
    compilerBoundaries.push({
      filePath: relativePath,
      owner: "<module>",
      directive,
    });
  }
  function visit(node) {
    if (ts.isFunctionLike(node) && node.body && ts.isBlock(node.body)) {
      for (const directive of collectCompilerOptOuts(node.body.statements)) {
        const owner = functionOwner(node, parsedSource);
        compilerBoundaries.push({
          filePath: relativePath,
          owner,
          directive,
        });
      }
    }
    ts.forEachChild(node, visit);
  }
  visit(parsedSource);
}
assert.deepEqual(
  compilerBoundaries.sort(
    (left, right) =>
      left.filePath.localeCompare(right.filePath) ||
      left.owner.localeCompare(right.owner),
  ),
  [],
  "앱에는 공통 테이블의 compiler 경계를 복제하지 않습니다.",
);

const diagnosticEslint = new ESLint({
  cwd: frontend,
  allowInlineConfig: false,
  overrideConfig: {
    rules: { "react-hooks/incompatible-library": "warn" },
  },
});
const diagnosticResults = await diagnosticEslint.lintFiles([
  "src/**/*.{cjs,cts,js,jsx,mjs,mts,ts,tsx}",
  "e2e/**/*.{cjs,cts,js,jsx,mjs,mts,ts,tsx}",
]);
const suppressionEslint = new ESLint({
  cwd: frontend,
  overrideConfig: {
    rules: { "react-hooks/incompatible-library": "warn" },
  },
});
const suppressionResults = await suppressionEslint.lintFiles([
  "src/**/*.{cjs,cts,js,jsx,mjs,mts,ts,tsx}",
  "e2e/**/*.{cjs,cts,js,jsx,mjs,mts,ts,tsx}",
]);

function assertLintFileSet(results, label) {
  const actual = [
    ...new Set(results.map((result) => path.resolve(result.filePath))),
  ].sort();
  assert.deepEqual(
    actual,
    frontendSourcePaths,
    `${label}가 src/e2e TypeScript 파일을 ignore하거나 추가할 수 없습니다.`,
  );
}

assertLintFileSet(diagnosticResults, "inline config 비활성 lint");
assertLintFileSet(suppressionResults, "suppression 탐지 lint");
assert.deepEqual(
  diagnosticResults.flatMap((result) =>
    result.messages
      .filter((message) => message.ruleId === "react-hooks/incompatible-library")
      .map((message) => ({ filePath: result.filePath, message })),
  ),
  [],
  "앱에서 incompatible-library hook이나 inline 우회를 추가할 수 없습니다.",
);
const incompatibleSuppressions = suppressionResults.flatMap((result) =>
  result.suppressedMessages.filter(
    (message) => message.ruleId === "react-hooks/incompatible-library",
  ),
);
assert.equal(
  incompatibleSuppressions.length,
  0,
  "frontend 전체에서 incompatible-library inline suppression을 허용하지 않습니다.",
);
console.log("frontend ESLint effective config 계약 통과");
