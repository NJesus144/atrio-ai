import { expect, test, vi } from "vitest";
import cases from "../../../contracts/logging/cases.json" with { type: "json" };
import type { LogEvent } from "../src/contracts.js";
import { logEvent } from "../src/logging.js";

test.each(cases)("$name", ({ value, valid }) => {
  const output = vi.spyOn(console, "log").mockImplementation(() => undefined);
  logEvent(value as LogEvent);
  const written: unknown = JSON.parse(String(output.mock.calls[0]?.[0]));
  output.mockRestore();
  expect(written).toEqual(
    valid ? value : { stage: "logging", result: "error", error_code: "REGISTRO_RECUSADO" },
  );
});
