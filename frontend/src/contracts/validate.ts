import { Ajv2020 } from "ajv/dist/2020.js";
import bundle from "../../../contracts/schemas/bundle.json" with { type: "json" };
import type { BoardTraceContracts } from "./generated/boardtrace.ts";
import { checkCalendarDate, checkModel } from "./checks.ts";

const validator = new Ajv2020({ strict: true, strictRequired: false });
validator.addFormat("date-time", {
  type: "string",
  validate: checkCalendarDate,
});
validator.addKeyword({
  keyword: "x-boardtrace-model",
  schemaType: "string",
  post: true,
  errors: false,
  validate: checkModel,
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
