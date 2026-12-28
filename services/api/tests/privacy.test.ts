import { expect, test } from "vitest";
import cases from "../../../contracts/privacy/cases.json" with { type: "json" };
import stress from "../../../contracts/privacy/stress.json" with { type: "json" };
import { maskPersonalData } from "../src/privacy.js";

test.each(cases)("$name", ({ text, masked }) => {
  expect(maskPersonalData(text)).toBe(masked);
  expect(maskPersonalData(masked)).toBe(masked);
});

test.each(stress)("long text is masked in less than a second: %j", (unit) => {
  const text = unit.repeat(Math.ceil(100_000 / unit.length)).slice(0, 100_000);
  const start = process.cpuUsage();
  maskPersonalData(text);
  const { user, system } = process.cpuUsage(start);
  expect(user + system).toBeLessThan(1_000_000);
});
