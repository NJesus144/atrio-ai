import policy from "../../../contracts/access/policy.json" with { type: "json" };
import { isAccessRequest } from "./contracts.js";

const rules = new Map(Object.entries(policy.profiles));

export function canRead(request: unknown): boolean {
  if (!isAccessRequest(request)) return false;
  const { person, document, date } = request;
  const rule = rules.get(person.profile);
  const documentTypes: string[] = rule?.document_types ?? [];
  if (!person.active || !documentTypes.includes(document.type)) return false;
  if (rule?.buildings === "all") return true;
  return (
    rule?.buildings === "linked" &&
    person.links.some(
      (link) =>
        link.building === document.building && link.start <= date && (link.end === null || date <= link.end),
    )
  );
}
