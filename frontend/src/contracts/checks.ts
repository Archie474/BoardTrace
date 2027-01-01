import { semanticChecks } from "./semantics.ts";

export function checkCalendarDate(value: string): boolean {
  const day = value.slice(0, 10);
  const time = Date.parse(value);
  return day > "0000-12-31" && Number.isFinite(time) && new Date(time).toISOString().slice(0, 10) === day;
}

export function checkModel(model: string, data: unknown): boolean {
  const check = semanticChecks.get(model);
  if (!check) throw new Error(`Missing contract check for ${model}`);
  return check(data);
}
