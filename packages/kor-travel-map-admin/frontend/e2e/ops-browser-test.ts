import { createRequire, registerHooks } from "node:module";
import { pathToFileURL } from "node:url";

// UI는 루트에, Playwright는 관리자 workspace에 설치된다. 공용 헬퍼를 읽는 동안에만
// 그 헬퍼의 Playwright import를 이 테스트와 같은 위치에서 해석한다.
function loadBrowserTest() {
  const local = createRequire(__filename);
  const helper = "@kor-travel/ui/ops-browser-test";
  const source = pathToFileURL(local.resolve(helper)).href;
  const shell = new URL("./admin-shell-browser-test.js", source).href;
  const hook = registerHooks({
    resolve(id, context, next) {
      if (id === "@playwright/test" && (context.parentURL === source || context.parentURL === shell)) {
        return next(id, { ...context, parentURL: pathToFileURL(__filename).href });
      }
      return next(id, context);
    },
  });
  try {
    return local(helper) as typeof import("@kor-travel/ui/ops-browser-test");
  } finally {
    hook.deregister();
  }
}

export const {
  expectAdminDrawerClosed,
  expectAdminDrawerLeft,
  expectAdminShellHeader,
  expectAdminShellNavigation,
  expectAdminShellWidth,
  expectCallTimeline,
  expectInboundCall,
  expectLogControls,
  expectMobileLogDetail,
} = loadBrowserTest();
