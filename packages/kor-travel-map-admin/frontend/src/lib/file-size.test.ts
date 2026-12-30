import { expect, it } from "vitest";

import { formatBytes } from "./file-size";

it.each([
  [undefined, "—"],
  [null, "—"],
  [0, "0 B"],
  [1023, "1,023 B"],
  [1024, "1 KiB"],
  [1536, "2 KiB"],
  [1048575, "1 MiB"],
  [3 * 1024 ** 3, "3 GiB"],
])("파일 크기 %s 바이트를 정수 단위 %s로 표시한다", (bytes, expected) => {
  expect(formatBytes(bytes)).toBe(expected);
});
