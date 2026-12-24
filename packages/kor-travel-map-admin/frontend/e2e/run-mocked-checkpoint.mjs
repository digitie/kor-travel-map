import { spawn, spawnSync } from "node:child_process";
import { pbkdf2Sync, randomBytes } from "node:crypto";
import {
  cpSync,
  mkdtempSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { createServer, request as httpRequest } from "node:http";
import { createRequire } from "node:module";
import { connect as connectTcp, isIP } from "node:net";
import os from "node:os";
import path from "node:path";

import { initializePasswordStore } from "@kor-travel/ui/admin-password-rotation";

import { frontendBuildInputs } from "../../../../scripts/frontend-build-inputs.mjs";
import { classifyMockedCheckpointOutcome } from "./mocked-checkpoint-outcome.mjs";
import { pollForResourceAbsence } from "./mocked-checkpoint-cleanup.mjs";

const checkpoints = new Set(["A", "B", "C", "D"]);
const [checkpoint, ...playwrightArgs] = process.argv.slice(2);
const repoRoot = path.resolve(process.cwd(), "../../..");
const playwrightEnvironment = {};
for (const name of [
  "CI",
  "HOME",
  "LANG",
  "LC_ALL",
  "LOGNAME",
  "PATH",
  "PLAYWRIGHT_BROWSERS_PATH",
  "SHELL",
  "TEMP",
  "TMP",
  "TMPDIR",
  "TZ",
  "USER",
]) {
  const value = process.env[name];
  if (value !== undefined) playwrightEnvironment[name] = value;
}

if (!checkpoint || !checkpoints.has(checkpoint)) {
  console.error(
    "사용법: npm run e2e:mocked:checkpoint -- <A|B|C|D> [--workers=<양의 정수>]",
  );
  process.exit(2);
}

const unsafeArgs = playwrightArgs.filter(
  (argument) => !/^--workers=[1-9][0-9]*$/.test(argument),
);
if (unsafeArgs.length > 0) {
  console.error(
    "checkpoint는 전체 suite를 보존하는 --workers=<양의 정수> 외 Playwright 인자를 허용하지 않습니다.",
  );
  process.exit(2);
}

const revision = process.env.MOCKED_E2E_REVISION ?? process.env.GITHUB_SHA;
if (!revision || !/^[0-9a-f]{40}$/.test(revision)) {
  console.error(
    "MOCKED_E2E_REVISION 또는 GITHUB_SHA에 exact 40자 SHA가 필요합니다.",
  );
  process.exit(2);
}

const headResult = spawnSync("git", ["rev-parse", "HEAD"], {
  cwd: repoRoot,
  encoding: "utf8",
});
const headRevision = headResult.stdout?.trim();
if (
  headResult.status !== 0 ||
  !headRevision ||
  !/^[0-9a-f]{40}$/.test(headRevision)
) {
  console.error(
    "checkpoint 실행 worktree의 exact Git HEAD를 확인할 수 없습니다.",
  );
  process.exit(2);
}
if (revision !== headRevision) {
  console.error(
    `checkpoint revision이 Git HEAD와 다릅니다: declared=${revision}, head=${headRevision}`,
  );
  process.exit(2);
}
const statusResult = spawnSync(
  "git",
  ["status", "--porcelain", "--untracked-files=normal"],
  {
    cwd: repoRoot,
    encoding: "utf8",
  },
);
if (statusResult.status !== 0 || statusResult.stdout.trim()) {
  console.error(
    "checkpoint는 tracked/untracked 변경이 없는 exact Git worktree에서만 실행할 수 있습니다.",
  );
  process.exit(2);
}

// 기본값을 두지 않는다. 12705는 **운영 admin UI 포트**라, 깜빡하고 실행하면 self-owned
// 컨테이너 대신 운영 UI를 친다(2026-08-20에 실제로 두 번 밟았다). checkpoint는 자기
// 컨테이너만 상대하므로 대상 포트는 호출자가 명시해야 한다.
const frontendBaseUrl = process.env.E2E_BASE_URL;
if (!frontendBaseUrl) {
  console.error(
    "E2E_BASE_URL을 명시해야 합니다. 기본값은 없습니다 — 운영 admin UI(12705)를 " +
      "실수로 치지 않도록 checkpoint 전용 loopback 포트를 직접 지정하세요.",
  );
  process.exit(2);
}
let parsedBaseUrl;
try {
  parsedBaseUrl = new URL(frontendBaseUrl);
} catch {
  console.error("E2E_BASE_URL에 유효한 loopback HTTP URL이 필요합니다.");
  process.exit(2);
}
const basePort = Number(parsedBaseUrl.port || "80");
if (
  parsedBaseUrl.protocol !== "http:" ||
  parsedBaseUrl.pathname !== "/" ||
  parsedBaseUrl.search ||
  parsedBaseUrl.hash ||
  parsedBaseUrl.username ||
  parsedBaseUrl.password ||
  parsedBaseUrl.hostname !== "127.0.0.1" ||
  !Number.isInteger(basePort) ||
  basePort < 1 ||
  basePort > 65_535
) {
  console.error(
    "E2E_BASE_URL은 경로·인증정보가 없는 127.0.0.1 HTTP URL이어야 합니다.",
  );
  process.exit(2);
}
const isolatedBuildEnvironment = {
  NEXT_PUBLIC_KOR_TRAVEL_MAP_API: "http://127.0.0.1:9",
  NEXT_PUBLIC_KOR_TRAVEL_MAP_DAGSTER_URL: "http://127.0.0.1:9",
  NEXT_PUBLIC_KOR_TRAVEL_GEO_BASE_URL: "http://127.0.0.1:9",
  NEXT_PUBLIC_VWORLD_API_KEY: "",
};
const sourceDigestResult = spawnSync(
  process.execPath,
  [path.join(repoRoot, "scripts/frontend-source-digest.mjs")],
  {
    cwd: repoRoot,
    encoding: "utf8",
    env: {
      ...playwrightEnvironment,
      ...isolatedBuildEnvironment,
    },
  },
);
const sourceDigest = sourceDigestResult.stdout?.trim();
if (
  sourceDigestResult.status !== 0 ||
  !sourceDigest ||
  !/^[0-9a-f]{64}$/.test(sourceDigest)
) {
  console.error("현재 frontend source digest를 계산할 수 없습니다.");
  process.exit(2);
}
// 선택: Playwright 산출물(HTML report·trace·screenshot·mocked-failure-report.json)을 runtime
// 디렉터리 정리 **전에** 이 경로로 복사한다. CI가 실패 증거를 artifact로 올리는 통로다
// (`scripts/ci-mocked-e2e.sh`). 이 값이 없으면 종전처럼 산출물은 정리와 함께 사라진다.
// 저장소 안을 가리키면 사후 `git status` 검사와 다음 실행의 clean 전제가 깨지므로 거부한다.
const artifactExportDirectory = process.env.MOCKED_E2E_ARTIFACT_DIR;
if (artifactExportDirectory !== undefined) {
  const resolvedExport = path.resolve(artifactExportDirectory);
  const relativeToRepo = path.relative(repoRoot, resolvedExport);
  if (
    !path.isAbsolute(artifactExportDirectory) ||
    relativeToRepo === "" ||
    (!relativeToRepo.startsWith("..") && !path.isAbsolute(relativeToRepo))
  ) {
    console.error(
      "MOCKED_E2E_ARTIFACT_DIR는 저장소 밖의 절대 경로여야 합니다.",
    );
    process.exit(2);
  }
}
const adminUsername = process.env.E2E_ADMIN_USERNAME ?? "admin";
const adminPassword = process.env.E2E_ADMIN_PASSWORD;
if (
  !adminPassword ||
  /[\r\n]/.test(adminUsername) ||
  /[\r\n]/.test(adminPassword)
) {
  console.error(
    "self-owned frontend 인증에 줄바꿈 없는 E2E_ADMIN_USERNAME/PASSWORD가 필요합니다.",
  );
  process.exit(2);
}

function base64Url(value) {
  return value.toString("base64url");
}

const passwordSalt = randomBytes(16);
const passwordHash = pbkdf2Sync(
  adminPassword,
  passwordSalt,
  310_000,
  32,
  "sha256",
);
const runtimeDirectory = mkdtempSync(
  path.join(os.tmpdir(), "ktm-mocked-checkpoint-"),
);
const buildContextDirectory = path.join(runtimeDirectory, "build-context");
const buildContextArchive = path.join(runtimeDirectory, "build-context.tar");
const imageIdPath = path.join(runtimeDirectory, "frontend-image.id");
const runtimeEnvPath = path.join(runtimeDirectory, "frontend.env");
const storageStatePath = path.join(runtimeDirectory, "admin-state.json");
const playwrightArtifactRoot = path.join(runtimeDirectory, "playwright");
// 컨테이너의 쓰기 가능한 곳은 tmpfs뿐이다. 계정 저장소를 여기서 만들어 넣는다.
const passwordStorePath = path.join(runtimeDirectory, "password.sqlite");
const containerPasswordStore = "/tmp/auth/password.sqlite";
const reporterOutcomePath = path.join(
  playwrightArtifactRoot,
  "mocked-failure-report.json",
);

const ownedContainerName = `ktm-mocked-e2e-${process.pid}-${randomBytes(6).toString("hex")}`;
const ownedNetworkName = `ktm-mocked-e2e-${process.pid}-${randomBytes(6).toString("hex")}-net`;
let ownedContainerId;
let ownedImageTag;
let ownedNetworkId;
let containerCreateAttempted = false;
let networkCreateAttempted = false;
let imageInspect;
let activeChild;
let denyProxyServer;
let frontendProxyServer;
let deniedNetworkAttempts = 0;
let filesystemCleaned = false;
let cleanupPromise;
const cleanupFailures = new Set();
let terminating = false;

function markCleanupFailure(code) {
  cleanupFailures.add(code);
}

function cleanupFilesystem() {
  if (filesystemCleaned) return;
  filesystemCleaned = true;
  try {
    rmSync(runtimeDirectory, { force: true, recursive: true });
  } catch {
    markCleanupFailure("cleanup_filesystem_failed");
  }
}

function runCleanupCommand(args, timeoutMs = 30_000) {
  return new Promise((resolve) => {
    const child = spawn("docker", args, {
      detached: process.platform !== "win32",
      stdio: ["ignore", "pipe", "pipe"],
    });
    const stdout = [];
    const stderr = [];
    child.stdout?.on("data", (chunk) => stdout.push(chunk));
    child.stderr?.on("data", (chunk) => stderr.push(chunk));
    let settled = false;
    const finish = (status = 1) => {
      if (settled) return;
      settled = true;
      clearTimeout(forceTimer);
      resolve({
        status,
        stderr: Buffer.concat(stderr).toString("utf8"),
        stdout: Buffer.concat(stdout).toString("utf8"),
      });
    };
    const forceTimer = setTimeout(() => {
      terminateChildGroup(child, "SIGKILL");
      finish(1);
    }, timeoutMs);
    child.once("error", () => finish(1));
    child.once("close", (status) => finish(status ?? 1));
  });
}

async function waitForResourceAbsence(listArgs) {
  return pollForResourceAbsence((remainingMs) =>
    runCleanupCommand(listArgs, Math.min(30_000, remainingMs)),
  );
}

async function cleanupOwnedNetwork() {
  if (!networkCreateAttempted) return;
  const listArgs = [
    "network",
    "ls",
    "-q",
    "--filter",
    `name=^${ownedNetworkName}$`,
  ];
  const inspected = await runCleanupCommand([
    "network",
    "inspect",
    "--format",
    '{{.Id}} {{index .Labels "io.kortravelmap.mocked-e2e-owned"}}',
    ownedNetworkName,
  ]);
  if (inspected.status !== 0) {
    if (await waitForResourceAbsence(listArgs)) return;
    markCleanupFailure("cleanup_network_ownership_unverified");
    return;
  }
  const [observedId, ownedLabel, ...extra] = inspected.stdout.trim().split(/\s+/);
  if (
    extra.length !== 0 ||
    ownedLabel !== "true" ||
    !/^[0-9a-f]{64}$/.test(observedId ?? "") ||
    (ownedNetworkId !== undefined && observedId !== ownedNetworkId)
  ) {
    markCleanupFailure("cleanup_network_identity_mismatch");
    return;
  }
  await runCleanupCommand(["network", "rm", ownedNetworkName]);
  if (!(await waitForResourceAbsence(listArgs))) {
    markCleanupFailure("cleanup_network_remaining");
  }
}

async function cleanupOwnedContainer() {
  if (!containerCreateAttempted) return;
  const listArgs = [
    "ps",
    "-aq",
    "--no-trunc",
    "--filter",
    `name=^${ownedContainerName}$`,
  ];
  const inspected = await runCleanupCommand([
    "inspect",
    "--format",
    '{{.Id}} {{index .Config.Labels "io.kortravelmap.mocked-e2e-owned"}}',
    ownedContainerName,
  ]);
  if (inspected.status !== 0) {
    if (await waitForResourceAbsence(listArgs)) return;
    markCleanupFailure("cleanup_container_ownership_unverified");
    return;
  }
  const [observedId, ownedLabel, ...extra] = inspected.stdout.trim().split(/\s+/);
  if (
    extra.length !== 0 ||
    ownedLabel !== "true" ||
    !/^[0-9a-f]{64}$/.test(observedId ?? "") ||
    (ownedContainerId !== undefined && observedId !== ownedContainerId)
  ) {
    markCleanupFailure("cleanup_container_identity_mismatch");
    return;
  }
  await runCleanupCommand(["rm", "-f", observedId]);
  if (!(await waitForResourceAbsence(listArgs))) {
    markCleanupFailure("cleanup_container_remaining");
  }
}

async function cleanupOwnedImage() {
  if (!ownedImageTag) return;
  const listArgs = [
    "image",
    "ls",
    "-q",
    "--no-trunc",
    ownedImageTag,
  ];
  const inspected = await runCleanupCommand([
    "image",
    "inspect",
    "--format",
    "{{.Id}}",
    ownedImageTag,
  ]);
  if (inspected.status !== 0) {
    if (await waitForResourceAbsence(listArgs)) return;
    markCleanupFailure("cleanup_image_ownership_unverified");
    return;
  }
  const observedId = inspected.stdout.trim();
  if (
    !/^sha256:[0-9a-f]{64}$/.test(observedId) ||
    (imageInspect !== undefined && observedId !== imageInspect.Id)
  ) {
    markCleanupFailure("cleanup_image_identity_mismatch");
    return;
  }
  await runCleanupCommand(["image", "rm", "-f", ownedImageTag]);
  if (!(await waitForResourceAbsence(listArgs))) {
    markCleanupFailure("cleanup_image_remaining");
  }
}

function closeDenyProxy() {
  return new Promise((resolve) => {
    if (!denyProxyServer) {
      resolve();
      return;
    }
    const server = denyProxyServer;
    denyProxyServer = undefined;
    server.close(() => resolve());
    server.closeAllConnections();
  });
}

function closeFrontendProxy() {
  return new Promise((resolve) => {
    if (!frontendProxyServer) {
      resolve();
      return;
    }
    const server = frontendProxyServer;
    frontendProxyServer = undefined;
    server.close(() => resolve());
    server.closeAllConnections();
  });
}

function cleanup() {
  cleanupFilesystem();
  cleanupPromise ??= (async () => {
    await closeDenyProxy();
    await closeFrontendProxy();
    await cleanupOwnedContainer();
    await cleanupOwnedNetwork();
    await cleanupOwnedImage();
  })();
  return cleanupPromise;
}

function startFrontendProxy(targetHost) {
  return new Promise((resolve, reject) => {
    if (isIP(targetHost) !== 4) {
      reject(new Error("frontend internal IPv4 identity가 올바르지 않습니다."));
      return;
    }
    const server = createServer((request, response) => {
      const upstream = httpRequest(
        {
          headers: request.headers,
          host: targetHost,
          method: request.method,
          path: request.url,
          port: basePort,
        },
        (upstreamResponse) => {
          response.writeHead(
            upstreamResponse.statusCode ?? 502,
            upstreamResponse.headers,
          );
          upstreamResponse.pipe(response);
        },
      );
      upstream.on("error", () => {
        if (!response.headersSent) response.writeHead(502);
        response.end();
      });
      request.pipe(upstream);
    });
    server.on("upgrade", (request, socket, head) => {
      const upstream = connectTcp(basePort, targetHost, () => {
        const headers = Object.entries(request.headers)
          .flatMap(([name, value]) =>
            Array.isArray(value)
              ? value.map((item) => `${name}: ${item}`)
              : [`${name}: ${value ?? ""}`],
          )
          .join("\r\n");
        upstream.write(
          `${request.method} ${request.url} HTTP/${request.httpVersion}\r\n${headers}\r\n\r\n`,
        );
        if (head.length > 0) upstream.write(head);
        socket.pipe(upstream).pipe(socket);
      });
      upstream.on("error", () => socket.destroy());
    });
    server.once("error", reject);
    server.listen(basePort, "127.0.0.1", () => {
      frontendProxyServer = server;
      resolve();
    });
  });
}

function startDenyProxy() {
  return new Promise((resolve, reject) => {
    const server = createServer((_request, response) => {
      deniedNetworkAttempts += 1;
      response.writeHead(502, {
        connection: "close",
        "content-type": "text/plain",
      });
      response.end("mocked checkpoint external network denied\n");
    });
    server.on("connect", (_request, socket) => {
      deniedNetworkAttempts += 1;
      socket.end("HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n");
    });
    server.on("upgrade", (_request, socket) => {
      deniedNetworkAttempts += 1;
      socket.end("HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n");
    });
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      if (!address || typeof address === "string") {
        server.close();
        reject(new Error("mocked deny proxy의 loopback port를 확인할 수 없습니다."));
        return;
      }
      denyProxyServer = server;
      resolve(`http://127.0.0.1:${address.port}`);
    });
  });
}

function terminateChildGroup(child, signal) {
  try {
    if (process.platform === "win32") {
      child.kill(signal);
    } else {
      process.kill(-child.pid, signal);
    }
  } catch {
    // 이미 종료된 child/process group은 cleanup 완료로 간주한다.
  }
}

async function handleSignal(signal, exitCode) {
  if (terminating) return;
  terminating = true;
  cleanupFilesystem();
  const child = activeChild;
  if (child?.pid) {
    const childExited = new Promise((resolve) => child.once("exit", resolve));
    terminateChildGroup(child, signal);
    const exited = await Promise.race([
      childExited.then(() => true),
      new Promise((resolve) => setTimeout(() => resolve(false), 750)),
    ]);
    if (!exited) {
      terminateChildGroup(child, "SIGKILL");
      await Promise.race([
        childExited,
        new Promise((resolve) => setTimeout(resolve, 750)),
      ]);
    }
  }
  await cleanup();
  const cleanupIssueCodes = [...cleanupFailures].sort();
  console.error(
    `[mocked-checkpoint] outcome ${JSON.stringify({
      schemaVersion: 1,
      classification:
        cleanupIssueCodes.length > 0 ? "infrastructure_failed" : "interrupted",
      exitCode: cleanupIssueCodes.length > 0 ? 2 : exitCode,
      issues:
        cleanupIssueCodes.length > 0
          ? cleanupIssueCodes
          : ["runner_received_signal"],
      runnerSignal: signal,
    })}`,
  );
  process.exit(cleanupIssueCodes.length > 0 ? 2 : exitCode);
}

const signalExitCodes = new Map([
  ["SIGHUP", 129],
  ["SIGINT", 130],
  ["SIGTERM", 143],
]);
for (const [signal, exitCode] of signalExitCodes) {
  process.on(signal, () => {
    void handleSignal(signal, exitCode);
  });
}

function runManagedChild(command, args, options = {}) {
  return new Promise((resolve) => {
    const { captureOutput = false, ...spawnOptions } = options;
    const child = spawn(command, args, {
      ...spawnOptions,
      detached: process.platform !== "win32",
      stdio: captureOutput ? ["ignore", "pipe", "pipe"] : spawnOptions.stdio,
    });
    activeChild = child;
    let stdout = "";
    let stderr = "";
    if (captureOutput) {
      child.stdout.setEncoding("utf8");
      child.stderr.setEncoding("utf8");
      child.stdout.on("data", (chunk) => {
        stdout += chunk;
      });
      child.stderr.on("data", (chunk) => {
        stderr += chunk;
      });
    }
    let settled = false;
    child.once("error", (error) => {
      if (settled) return;
      settled = true;
      if (activeChild === child) activeChild = undefined;
      resolve({ error, status: 1, stderr, stdout });
    });
    child.once("exit", (status, signal) => {
      if (settled) return;
      settled = true;
      if (activeChild === child) activeChild = undefined;
      resolve({ signal, status: status ?? 1, stderr, stdout });
    });
  });
}

async function inspectOwnedContainer() {
  const inspectResult = await runManagedChild(
    "docker",
    ["inspect", ownedContainerId],
    { captureOutput: true },
  );
  let inspected;
  try {
    const parsed = JSON.parse(inspectResult.stdout);
    inspected = Array.isArray(parsed) ? parsed.at(0) : undefined;
  } catch {
    inspected = undefined;
  }
  if (
    inspectResult.status !== 0 ||
    !inspected ||
    inspected.Id !== ownedContainerId ||
    inspected.Image !== imageInspect.Id ||
    inspected.State?.Running !== true
  ) {
    throw new Error(
      "runner가 생성한 frontend container의 실행 identity를 확인할 수 없습니다.",
    );
  }
  return inspected;
}

async function inspectBuiltImage(builtImageId) {
  const inspectResult = await runManagedChild(
    "docker",
    ["image", "inspect", builtImageId],
    { captureOutput: true },
  );
  let inspected;
  try {
    const parsed = JSON.parse(inspectResult.stdout);
    inspected = Array.isArray(parsed) ? parsed.at(0) : undefined;
  } catch {
    inspected = undefined;
  }
  if (
    inspectResult.status !== 0 ||
    !inspected ||
    inspected.Id !== builtImageId ||
    inspected.Config?.Labels?.["org.opencontainers.image.revision"] !== revision
  ) {
    throw new Error(
      "self-built frontend immutable image ID/revision label이 checkpoint와 다릅니다.",
    );
  }
  return inspected;
}

function compactDiagnostic(value) {
  return value
    .replace(
      /((?:password|passwd|secret|token|api[_-]?key)[A-Z0-9_]*)=[^\s]+/gi,
      "$1=<redacted>",
    )
    .replace(/[\r\n]+/g, " | ")
    .trim()
    .slice(-2_000);
}

async function frontendReadinessDiagnostic() {
  if (!ownedContainerId) return "container=unavailable";
  const stateResult = await runManagedChild(
    "docker",
    [
      "inspect",
      "--format",
      "{{json .State}}",
      ownedContainerId,
    ],
    { captureOutput: true },
  );
  const logsResult = await runManagedChild(
    "docker",
    ["logs", "--tail", "40", ownedContainerId],
    { captureOutput: true },
  );
  const state =
    stateResult.status === 0
      ? compactDiagnostic(stateResult.stdout)
      : `inspect_exit=${stateResult.status}`;
  const logs = compactDiagnostic(
    `${logsResult.stdout}\n${logsResult.stderr}`,
  );
  return `state=${state || "empty"}; logs=${logs || "empty"}`;
}

async function readBuildInfo(timeoutMs) {
  let lastError = "응답 없음";
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(
        new URL("/api/build-info", frontendBaseUrl),
        {
          headers: { accept: "application/json" },
          signal: AbortSignal.timeout(Math.min(2_000, timeoutMs)),
        },
      );
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }
      const payload = await response.json();
      const observedRevision =
        typeof payload === "object" &&
        payload !== null &&
        "revision" in payload &&
        typeof payload.revision === "string"
          ? payload.revision
          : undefined;
      const observedSourceDigest =
        typeof payload === "object" &&
        payload !== null &&
        "source_digest" in payload &&
        typeof payload.source_digest === "string"
          ? payload.source_digest
          : undefined;
      if (observedRevision && observedSourceDigest) {
        return {
          revision: observedRevision,
          sourceDigest: observedSourceDigest,
        };
      }
      lastError = "필수 필드 없음";
    } catch (error) {
      lastError = error instanceof Error ? error.message : String(error);
    }
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  const diagnostic = await frontendReadinessDiagnostic();
  throw new Error(
    `self-owned frontend build-info를 확인할 수 없습니다: ${lastError}; ${diagnostic}`,
  );
}

function readReporterOutcome() {
  try {
    const report = JSON.parse(readFileSync(reporterOutcomePath, "utf8"));
    if (
      report?.schemaVersion !== 3 ||
      typeof report.gatePassed !== "boolean" ||
      !Number.isInteger(report.discoveredTests) ||
      typeof report.originalStatus !== "string"
    ) {
      return undefined;
    }
    return {
      discoveredTests: report.discoveredTests,
      gatePassed: report.gatePassed,
      originalStatus: report.originalStatus,
    };
  } catch {
    return undefined;
  }
}

let playwrightChild;
let reporterOutcome;
let runnerFailure;
let runnerPhase = "setup";
const postconditionFailures = [];
try {
  const archiveResult = await runManagedChild(
    "git",
    ["archive", "--format=tar", `--output=${buildContextArchive}`, "HEAD"],
    { captureOutput: true, cwd: repoRoot },
  );
  if (archiveResult.status !== 0) {
    throw new Error("exact HEAD build context archive를 만들 수 없습니다.");
  }
  const mkdirResult = await runManagedChild(
    "mkdir",
    ["-p", buildContextDirectory],
    {
      captureOutput: true,
    },
  );
  const extractResult = await runManagedChild(
    "tar",
    ["-xf", buildContextArchive, "-C", buildContextDirectory],
    {
      captureOutput: true,
    },
  );
  if (mkdirResult.status !== 0 || extractResult.status !== 0) {
    throw new Error("exact HEAD build context archive를 펼칠 수 없습니다.");
  }
  ownedImageTag =
    `kor-travel-map-mocked-e2e:${revision.slice(0, 12)}-` +
    `${process.pid}-${randomBytes(6).toString("hex")}`;
  const publicBuildArgs = frontendBuildInputs(isolatedBuildEnvironment).flatMap(
    ([name, value]) => ["--build-arg", `${name}=${value}`],
  );
  const buildResult = await runManagedChild(
    "docker",
    [
      "build",
      "--iidfile",
      imageIdPath,
      "--build-arg",
      `KOR_TRAVEL_MAP_GIT_COMMIT=${revision}`,
      ...publicBuildArgs,
      "-f",
      path.join(buildContextDirectory, "docker/frontend.Dockerfile"),
      "-t",
      ownedImageTag,
      buildContextDirectory,
    ],
    { stdio: "inherit" },
  );
  if (buildResult.error || buildResult.status !== 0) {
    throw new Error("exact HEAD frontend image를 빌드할 수 없습니다.");
  }
  const builtImageId = readFileSync(imageIdPath, "utf8").trim();
  if (!/^sha256:[0-9a-f]{64}$/.test(builtImageId)) {
    throw new Error(
      "빌드한 frontend image의 immutable ID를 확인할 수 없습니다.",
    );
  }
  imageInspect = await inspectBuiltImage(builtImageId);
  writeFileSync(
    runtimeEnvPath,
    [
      `PORT=${basePort}`,
      `KOR_TRAVEL_MAP_UI_ADMIN_USERNAME=${adminUsername}`,
      `KOR_TRAVEL_MAP_UI_ADMIN_PASSWORD_HASH=pbkdf2_sha256$310000$${base64Url(passwordSalt)}$${base64Url(passwordHash)}`,
      `KOR_TRAVEL_MAP_UI_PASSWORD_DB=${containerPasswordStore}`,
      `KOR_TRAVEL_MAP_UI_SESSION_SECRET=${base64Url(randomBytes(32))}`,
      `KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET=${base64Url(randomBytes(32))}`,
      "KOR_TRAVEL_MAP_API_INTERNAL_URL=http://127.0.0.1:9",
      "HOSTNAME=0.0.0.0",
      "",
    ].join("\n"),
    { encoding: "utf8", mode: 0o600 },
  );
  networkCreateAttempted = true;
  const networkResult = await runManagedChild(
    "docker",
    [
      "network",
      "create",
      "--internal",
      "--label",
      "io.kortravelmap.mocked-e2e-owned=true",
      ownedNetworkName,
    ],
    { captureOutput: true },
  );
  const createdNetworkId = networkResult.stdout?.trim();
  if (
    networkResult.status !== 0 ||
    !createdNetworkId ||
    !/^[0-9a-f]{64}$/.test(createdNetworkId)
  ) {
    throw new Error("self-owned mocked internal network를 생성할 수 없습니다.");
  }
  ownedNetworkId = createdNetworkId;
  containerCreateAttempted = true;
  const createResult = await runManagedChild(
    "docker",
    [
      "create",
      "--name",
      ownedContainerName,
      "--label",
      "io.kortravelmap.mocked-e2e-owned=true",
      "--network",
      ownedNetworkName,
      "--read-only",
      "--cap-drop",
      "ALL",
      "--security-opt",
      "no-new-privileges:true",
      "--tmpfs",
      "/tmp:rw,noexec,nosuid,nodev,size=64m",
      "--env-file",
      runtimeEnvPath,
      imageInspect.Id,
    ],
    { captureOutput: true },
  );
  rmSync(runtimeEnvPath, { force: true });
  const createdContainerId = createResult.stdout?.trim();
  if (
    createResult.status !== 0 ||
    !createdContainerId ||
    !/^[0-9a-f]{64}$/.test(createdContainerId)
  ) {
    throw new Error("self-owned frontend container를 생성할 수 없습니다.");
  }
  ownedContainerId = createdContainerId;
  const startResult = await runManagedChild(
    "docker",
    ["start", ownedContainerId],
    { captureOutput: true },
  );
  if (startResult.status !== 0) {
    throw new Error("self-owned frontend container를 시작할 수 없습니다.");
  }
  initializePasswordStore(passwordStorePath, adminUsername);
  const storeResult = await runManagedChild(
    "docker",
    [
      "exec",
      ownedContainerId,
      "node",
      "-e",
      `const fs = require("node:fs");
       fs.mkdirSync("/tmp/auth", { mode: 0o700 });
       fs.writeFileSync("${containerPasswordStore}", Buffer.from(process.argv[1], "base64"), { mode: 0o600 });`,
      readFileSync(passwordStorePath).toString("base64"),
    ],
    { captureOutput: true },
  );
  if (storeResult.status !== 0) {
    throw new Error("self-owned frontend container에 계정 저장소를 만들 수 없습니다.");
  }
  const containerInspect = await inspectOwnedContainer();
  const frontendContainerIp =
    containerInspect.NetworkSettings?.Networks?.[ownedNetworkName]?.IPAddress;
  if (!frontendContainerIp || isIP(frontendContainerIp) !== 4) {
    throw new Error("self-owned frontend internal IPv4 identity를 확인할 수 없습니다.");
  }
  await startFrontendProxy(frontendContainerIp);
  const frontendBuildInfo = await readBuildInfo(30_000);
  if (frontendBuildInfo.revision !== revision) {
    throw new Error(
      `실제 frontend revision이 checkpoint와 다릅니다: declared=${revision}, frontend=${frontendBuildInfo.revision}`,
    );
  }
  if (frontendBuildInfo.sourceDigest !== sourceDigest) {
    throw new Error(
      `실제 frontend source digest가 checkpoint worktree와 다릅니다: expected=${sourceDigest}, frontend=${frontendBuildInfo.sourceDigest}`,
    );
  }

  const require = createRequire(import.meta.url);
  const playwrightCli = require.resolve("@playwright/test/cli");
  const denyProxyUrl = await startDenyProxy();
  runnerPhase = "playwright";
  playwrightChild = await runManagedChild(
    process.execPath,
    [
      playwrightCli,
      "test",
      ...playwrightArgs,
      artifactExportDirectory === undefined
        ? "--reporter=list,./e2e/mocked-failure-reporter.ts"
        : "--reporter=list,html,./e2e/mocked-failure-reporter.ts",
    ],
    {
      env: {
        ...playwrightEnvironment,
        MOCKED_E2E_CHECKPOINT: checkpoint,
        MOCKED_E2E_REVISION: revision,
        MOCKED_E2E_VERIFIED_REVISION: headRevision,
        MOCKED_E2E_VERIFIED_FRONTEND_REVISION: frontendBuildInfo.revision,
        MOCKED_E2E_VERIFIED_FRONTEND_SOURCE_DIGEST:
          frontendBuildInfo.sourceDigest,
        MOCKED_E2E_VERIFIED_FRONTEND_IMAGE_ID: imageInspect.Id,
        MOCKED_E2E_VERIFIED_FRONTEND_CONTAINER_ID: containerInspect.Id,
        MOCKED_E2E_ALLOWED_ORIGIN: parsedBaseUrl.origin,
        MOCKED_E2E_DENY_PROXY: denyProxyUrl,
        E2E_ADMIN_USERNAME: adminUsername,
        E2E_ADMIN_PASSWORD: adminPassword,
        E2E_BASE_URL: parsedBaseUrl.origin,
        NEXT_PUBLIC_KOR_TRAVEL_MAP_API: "http://127.0.0.1:9",
        NEXT_PUBLIC_KOR_TRAVEL_MAP_DAGSTER_URL: "http://127.0.0.1:9",
        NEXT_PUBLIC_KOR_TRAVEL_GEO_BASE_URL: "http://127.0.0.1:9",
        NEXT_PUBLIC_VWORLD_API_KEY: "",
        E2E_STORAGE_STATE: storageStatePath,
        PLAYWRIGHT_ARTIFACT_ROOT: playwrightArtifactRoot,
        PLAYWRIGHT_HTML_OUTPUT_DIR: path.join(playwrightArtifactRoot, "report"),
        PLAYWRIGHT_HTML_OPEN: "never",
      },
      stdio: "inherit",
    },
  );
  reporterOutcome = readReporterOutcome();
  runnerPhase = "postconditions";
  const postHeadResult = await runManagedChild(
    "git",
    ["rev-parse", "HEAD"],
    { captureOutput: true, cwd: repoRoot },
  );
  const postStatusResult = await runManagedChild(
    "git",
    ["status", "--porcelain", "--untracked-files=normal"],
    { captureOutput: true, cwd: repoRoot },
  );
  const postSourceDigestResult = await runManagedChild(
    process.execPath,
    [path.join(repoRoot, "scripts/frontend-source-digest.mjs")],
    {
      captureOutput: true,
      cwd: repoRoot,
      env: {
        ...playwrightEnvironment,
        ...isolatedBuildEnvironment,
      },
    },
  );
  if (
    postHeadResult.status !== 0 ||
    postHeadResult.stdout.trim() !== headRevision ||
    postStatusResult.status !== 0 ||
    postStatusResult.stdout.trim() ||
    postSourceDigestResult.status !== 0 ||
    postSourceDigestResult.stdout.trim() !== sourceDigest
  ) {
    postconditionFailures.push("postcondition_worktree_changed");
  }
  try {
    const postContainerInspect = await inspectOwnedContainer();
    const postBuildInfo = await readBuildInfo(5_000);
    if (
      postContainerInspect.Id !== containerInspect.Id ||
      postBuildInfo.revision !== frontendBuildInfo.revision ||
      postBuildInfo.sourceDigest !== frontendBuildInfo.sourceDigest
    ) {
      postconditionFailures.push("postcondition_frontend_identity_changed");
    }
  } catch {
    postconditionFailures.push("postcondition_frontend_identity_unavailable");
  }
  if (deniedNetworkAttempts !== 0) {
    postconditionFailures.push("postcondition_denied_network_attempted");
  }
} catch (error) {
  runnerFailure = `runner_${runnerPhase}_failed`;
  // 메시지는 runner가 직접 만든 문장이고, 컨테이너 로그를 담는 진단은 이미
  // compactDiagnostic이 비밀 값을 가린다. 이름만 찍으면 CI에서 어느 단계가 왜 죽었는지
  // 알 수 없다(로그에 `runner_setup_failed: Error`만 남았다).
  console.error(
    `[mocked-checkpoint] ${runnerFailure}: ${
      error instanceof Error
        ? compactDiagnostic(`${error.name}: ${error.message}`)
        : "unknown_error"
    }`,
  );
} finally {
  if (artifactExportDirectory !== undefined) {
    try {
      cpSync(playwrightArtifactRoot, artifactExportDirectory, {
        force: true,
        recursive: true,
      });
    } catch (error) {
      // Playwright가 시작도 못 했으면 복사할 산출물이 없다 — 그건 이미 runner 실패다.
      if (playwrightChild || error?.code !== "ENOENT") {
        markCleanupFailure("artifact_export_failed");
      }
    }
  }
  await cleanup();
}
const outcome = classifyMockedCheckpointOutcome({
  child: playwrightChild
    ? {
        signal: playwrightChild.signal ?? null,
        spawnError: Boolean(playwrightChild.error),
        status: playwrightChild.status,
      }
    : undefined,
  cleanupFailures: [...cleanupFailures],
  postconditionFailures,
  reporter: reporterOutcome,
  runnerFailure,
});
console.log(`[mocked-checkpoint] outcome ${JSON.stringify(outcome)}`);
process.exit(outcome.exitCode);
