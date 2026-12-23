#!/usr/bin/env node
// 빌드 때 그려야 할 관리 화면이 요청 때 그리는 화면으로 바뀌면 실패한다.
//
// 루트 layout·not-found가 요청 값을 읽으면 모든 화면이 한꺼번에 동적으로 바뀌는데 빌드와 화면 시험은 그대로
// 통과한다. `next build` 뒤에 부른다: node scripts/check-static-pages.mjs <.next 폴더>

import { readFileSync } from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

/** 주소의 검색 조건이나 세션을 서버에서 읽어 요청 때 그리는 화면. 새로 더할 때는 그 이유가 있어야 한다. */
export const DYNAMIC_PAGES = new Set([
  "/admin/features",
  "/admin/issues",
  "/login",
  "/ops/dagster",
  "/ops/failures",
  "/ops/logs",
  "/ops/pipeline",
]);

/**
 * @param {Record<string, string>} appPaths `app-path-routes-manifest.json`
 * @param {Record<string, unknown>} prerendered `prerender-manifest.json`의 `routes`
 */
export function checkStaticPages(appPaths, prerendered) {
  const pages = [
    ...new Set(
      Object.entries(appPaths)
        .filter(([source, route]) => source.endsWith("/page") && !route.includes("["))
        .map(([, route]) => route),
    ),
  ].sort();
  const isStatic = (route) => Object.hasOwn(prerendered, route);
  return {
    checked: pages.length,
    unexpected: pages.filter((route) => !isStatic(route) && !DYNAMIC_PAGES.has(route)),
    stale: [...DYNAMIC_PAGES].filter((route) => !pages.includes(route) || isStatic(route)).sort(),
  };
}

function main(buildDir) {
  const read = (name) => JSON.parse(readFileSync(path.join(buildDir, name), "utf8"));
  const { checked, unexpected, stale } = checkStaticPages(
    read("app-path-routes-manifest.json"),
    read("prerender-manifest.json").routes,
  );
  for (const route of unexpected) console.error(`정적이어야 할 화면이 요청 때 그려진다: ${route}`);
  for (const route of stale) console.error(`DYNAMIC_PAGES에서 뺄 화면(없거나 정적이다): ${route}`);
  if (unexpected.length || stale.length) return 1;
  console.log(`화면 ${checked}개 확인: 정적 ${checked - DYNAMIC_PAGES.size}개, 동적 ${DYNAMIC_PAGES.size}개`);
  return 0;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  if (!process.argv[2]) {
    console.error("사용법: node scripts/check-static-pages.mjs <.next 폴더>");
    process.exit(2);
  }
  process.exit(main(process.argv[2]));
}
