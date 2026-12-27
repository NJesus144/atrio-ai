import { isLogEvent, type LogEvent } from "./contracts.js";

export function logEvent(event: LogEvent): void {
  const refused = { stage: "logging", result: "error", error_code: "REGISTRO_RECUSADO" };
  console.log(JSON.stringify(isLogEvent(event) ? event : refused));
}
