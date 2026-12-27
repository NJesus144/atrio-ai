import { expect, test } from "vitest";
import { loadConfig } from "../src/config.js";

test("reads the environment", () => {
  expect(loadConfig({ ATRIO_ENVIRONMENT: "local" })).toEqual({ environment: "local" });
});

test.each([{}, { ATRIO_ENVIRONMENT: "production" }])("refuses to start with %o", (env) => {
  expect(() => loadConfig(env)).toThrow("ATRIO_ENVIRONMENT");
});

test("tests cannot reach the network", async () => {
  const error: unknown = await fetch("http://192.0.2.1").catch((reason: unknown) => reason);
  expect((error as Error).cause).toMatchObject({ message: "Network access is blocked in tests" });
});
