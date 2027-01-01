import { Ajv2020 } from "ajv/dist/2020.js";
import bundle from "../../../contracts/schemas/bundle.json" with { type: "json" };
import type { BoardTraceContracts } from "./generated/boardtrace.ts";
import { semanticChecks } from "./semantics.ts";

const validator = new Ajv2020({ strict: true, strictRequired: false });
validator.addFormat("date-time", {
  type: "string",
  validate(value: string) {
    const day = value.slice(0, 10);
    const time = Date.parse(value);
    return day > "0000-12-31" && Number.isFinite(time) && new Date(time).toISOString().slice(0, 10) === day;
  },
});
validator.addKeyword({
  keyword: "x-boardtrace-model",
  schemaType: "string",
  post: true,
  errors: false,
  validate(model: string, data: unknown): boolean {
    const check = semanticChecks.get(model);
    if (!check) throw new Error(`Missing contract check for ${model}`);
    return check(data);
  },
});
validator.addSchema(bundle);

export type ContractName = keyof BoardTraceContracts;

export function validateContract<K extends ContractName>(name: K, data: unknown): data is BoardTraceContracts[K] {
  if (!Object.hasOwn(bundle.properties, name)) throw new Error(`Unknown contract: ${name}`);
  const check = validator.getSchema(bundle.$id + "#/$defs/" + name);
  if (!check) throw new Error(`Missing contract: ${name}`);
  return check(data) === true;
}

export { feedbackMatchesPlan } from "./semantics.ts";
