import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { expect, it } from "vitest";

const SRC = join(process.cwd(), "src");
const sources = readdirSync(SRC, { recursive: true, encoding: "utf8" })
  .filter((path) => path.endsWith(".tsx") && !path.endsWith(".test.tsx"))
  .map((path) => ({ path, text: readFileSync(join(SRC, path), "utf8") }));

/** 라벨이 있는 칸 한 덩어리. `FilterField`는 안쪽 칸까지, `Form*`은 여는 태그까지다. */
const FIELDS = /<FilterField\b[\s\S]*?<\/FilterField>|<Form(?:Field|Select|TextArea)\b(?:(?!<Form)[\s\S])*?\n?\s*\/?>/g;

it("칸의 접근성 이름에는 보이는 라벨이 그대로 들어 있다", () => {
  let named = 0;
  const wrong = sources.flatMap(({ path, text }) =>
    [...text.matchAll(FIELDS)].flatMap(([field]) => {
      const label = /\blabel="([^"]+)"/.exec(field)?.[1];
      const name = /\baria-label=(?:"([^"]+)"|\{`([^`]+)`\})/.exec(field);
      if (!label || !name) return [];
      named += 1;
      return (name[1] ?? name[2]).includes(label) ? [] : [`${path}: ${label} / ${name[1] ?? name[2]}`];
    }),
  );
  expect(wrong).toEqual([]);
  expect(named).toBeGreaterThan(0);
});

it("도움말이 있는 FilterField는 라벨만 담은 이름을 따로 적는다", () => {
  // `FilterField`는 도움말까지 <label>로 감싼다. 이름을 적지 않으면 도움말이 이름에 섞인다.
  const hinted = sources.flatMap(({ path, text }) =>
    [...text.matchAll(FIELDS)]
      .map(([field]) => field)
      .filter((field) => field.startsWith("<FilterField") && /\bhint=/.test(field))
      .map((field) => ({ path, named: /\baria-label=/.test(field) })),
  );
  expect(hinted.length).toBeGreaterThan(0);
  expect(hinted.filter(({ named }) => !named)).toEqual([]);
});

it("화면 부품의 접근성 이름은 한글이거나 보이는 고유 이름이다", () => {
  const shown = new Set(["bbox", "provider dataset ID"]);
  const english = sources.flatMap(({ path, text }) =>
    [...text.matchAll(/\baria-?[lL]abel=(?:"([^"]+)"|\{`([^`$]+)`\})/g)]
      .map((match) => match[1] ?? match[2])
      .filter((name) => !/[가-힣]/.test(name) && !shown.has(name))
      .map((name) => `${path}: ${name}`),
  );
  expect(english).toEqual([]);
});
