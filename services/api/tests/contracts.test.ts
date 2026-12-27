import { expect, test } from "vitest";
import cases from "../../../contracts/questions/cases.json" with { type: "json" };
import { isQuestionMessage, isQuestionRequest } from "../src/contracts.js";

const contracts = new Map<string, (value: unknown) => boolean>([
  ["request", isQuestionRequest],
  ["message", isQuestionMessage],
]);

test.each(cases)("$name", ({ schema, value, valid }) => {
  expect(contracts.get(schema)?.(value)).toBe(valid);
});
