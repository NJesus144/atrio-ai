import { expect, test } from "vitest";
import cases from "../../../contracts/access/cases.json" with { type: "json" };
import { canRead } from "../src/access.js";

test.each(cases)("$name", ({ request, allowed }) => {
  expect(canRead(request)).toBe(allowed);
});
