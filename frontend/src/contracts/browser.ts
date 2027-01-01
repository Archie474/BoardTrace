import validators from "virtual:boardtrace-validators";
import type { BoardTraceContracts } from "./generated/boardtrace.ts";
import type { browserModels } from "./browser-models.ts";

export type ContractName = typeof browserModels[number];

export function validate<K extends ContractName>(name: K, data: unknown): data is BoardTraceContracts[K] {
  return validators[name]?.(data) === true;
}
