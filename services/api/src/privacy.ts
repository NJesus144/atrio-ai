import patterns from "../../../contracts/privacy/patterns.json" with { type: "json" };

const kept = patterns.kept.map(({ pattern }) => pattern).join("|");
const rules = patterns.masked.map(({ pattern, marker, skip_kept }) => ({
  expression: new RegExp((skip_kept ? `(${kept})|` : "()") + pattern, "gu"),
  marker,
}));

export function maskPersonalData(text: string): string {
  return rules.reduce(
    (masked, { expression, marker }) =>
      masked.replace(expression, (_match, keptText?: string) => keptText || marker),
    text,
  );
}
