import { Ajv2020 } from "ajv/dist/2020.js";
import accessRequestSchema from "../../../contracts/access/request.schema.json" with { type: "json" };
import logEventSchema from "../../../contracts/logging/event.schema.json" with { type: "json" };
import questionMessageSchema from "../../../contracts/questions/message.schema.json" with { type: "json" };
import questionRequestSchema from "../../../contracts/questions/request.schema.json" with { type: "json" };

export type AccessRequest = {
  person: {
    profile: string;
    active: boolean;
    links: { building: string; start: string; end: string | null }[];
  };
  document: { type: string; building: string };
  date: string;
};

export type LogEvent = {
  trace_id: string;
  stage: string;
  result: "ok" | "error";
  duration_ms?: number;
  error_code?: string;
};

const ajv = new Ajv2020();

export const isAccessRequest = ajv.compile<AccessRequest>(accessRequestSchema);
export const isLogEvent = ajv.compile<LogEvent>(logEventSchema);
export const isQuestionMessage = ajv.compile<{ question_id: string }>(questionMessageSchema);
export const isQuestionRequest = ajv.compile<{ question: string }>(questionRequestSchema);
