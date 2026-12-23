import type { NextConfig } from "next";
import path from "node:path";

const workspaceRoot = path.resolve(process.cwd(), "../../..");
const extraAllowedDevOrigins =
  process.env.NEXT_ALLOWED_DEV_ORIGINS?.split(",")
    .map((origin) => origin.trim())
    .filter((origin) => origin.length > 0) ?? [];

/**
 * Next.js config for kor-travel-map-admin-frontend.
 *
 * ADR 참조:
 * - ADR-025: Next.js + MapLibre GL + VWorld 지도
 * - ADR-029 → ADR-043: @kor-travel-map/map-marker-react는 workspace 내부 share (private:true).
 * - ADR-035: 운영 시 Cloudflare Tunnel/SSO 뒤에 둠 (코드에 인증 X).
 *
 * 운영 옵션 A (standalone): 12705 포트로 직접 listen. backend(12701) 별도.
 * 운영 옵션 B (FastAPI proxy): basePath를 `/ui`로 두고 FastAPI가 reverse proxy.
 *   현재는 옵션 A 기본 — basePath 미설정.
 */
const config: NextConfig = {
  reactStrictMode: true,
  // AGENTS.md는 저장소가 직접 관리한다. `next dev`가 규칙·업그레이드 블록을 써넣지 않게 한다.
  agentRules: false,
  experimental: { agentUpgrade: false },
  allowedDevOrigins: ["127.0.0.1", "localhost", ...extraAllowedDevOrigins],

  // Next.js 16 production build uses Turbopack by default. In this npm
  // workspace, set the repo root explicitly so Turbopack can resolve the
  // hoisted `next` package from root node_modules.
  turbopack: {
    root: workspaceRoot,
  },

  // Docker runtime image runs the traced standalone server instead of
  // `next start` with the full workspace dependency tree.
  output: "standalone",
  outputFileTracingRoot: workspaceRoot,
  // next/image의 최적화를 쓰지 않는다. 최적화 주소와 CPU별 sharp를 함께 뺀다.
  images: { unoptimized: true },
  outputFileTracingExcludes: { "*": ["**/node_modules/sharp/**/*", "**/node_modules/@img/**/*"] },
  // Manager의 ui-password 명령이 이미지 안에서 이 모듈을 불러온다. npm workspace라 저장소 루트에 설치된다.
  outputFileTracingIncludes: {
    "/*": ["package.json", "dist/admin-password.js", "dist/admin-password-rotation.js"].map(
      (file) => `../../../node_modules/@kor-travel/ui/${file}`,
    ),
  },

  // monorepo workspace의 @kor-travel-map/map-marker-react (ADR-029, ADR-043 — private:
  // true, registry 게시 X)를 transpile.
  transpilePackages: ["@kor-travel-map/map-marker-react"],

  // 디버그 UI는 내부망 전용 (ADR-005 + ADR-020 + ADR-035 admin 확장) — telemetry
  // 무의미.
  productionBrowserSourceMaps: false,
  poweredByHeader: false,
};

export default config;
