import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { feedbackMatchesPlan, validateContract } from "../../frontend/src/contracts/validate.ts";
import { semanticChecks } from "../../frontend/src/contracts/semantics.ts";

const fixtures = new URL("../../contracts/fixtures/", import.meta.url);
const load = (url) => JSON.parse(readFileSync(url, "utf8"));
const cases = load(new URL("cases.json", fixtures));

function sample(file, path = []) {
  return path.reduce((value, key) => value[key], load(new URL(`valid/${file}.json`, fixtures)));
}

function parent(data, path) {
  return path.slice(0, -1).reduce((value, key) => value[key], data);
}

function variant(data, entry) {
  for (const [path, value] of entry.set ?? []) parent(data, path)[path.at(-1)] = value;
  for (const path of entry.remove ?? []) {
    const container = parent(data, path);
    if (Array.isArray(container)) container.splice(path.at(-1), 1);
    else delete container[path.at(-1)];
  }
  return data;
}

test("every public validator compiles and semantic annotations have implementations", () => {
  const bundle = load(new URL("../../contracts/schemas/bundle.json", import.meta.url));
  const semanticNames = Object.values(bundle.$defs).map((value) => value["x-boardtrace-model"]).filter(Boolean);
  assert.deepEqual(semanticNames.sort(), [...semanticChecks.keys()].sort());
  for (const name of Object.keys(bundle.properties)) assert.equal(validateContract(name, null), false, name);
});

for (const entry of cases.shapes) {
  test(`shape: ${entry.id}`, () => {
    assert.equal(validateContract(entry.schema, variant(sample(entry.file, entry.path), entry)), entry.accept);
  });
}

for (const entry of cases.bindings) {
  test(`binding: ${entry.id}`, () => {
    const plan = sample(entry.plan);
    const feedback = variant(sample("feedback-workflow", ["events", entry.feedback]), entry);
    assert.ok(validateContract("StagePlan", plan));
    assert.ok(validateContract("FeedbackEvent", feedback));
    assert.equal(feedbackMatchesPlan(plan, feedback), entry.accept);
  });
}

test("zero and negative measurements survive validation; nonfinite values are rejected", () => {
  const zero = sample("feedback-workflow", ["events", "consultation"]);
  const negative = sample("feedback-workflow", ["events", "stage"]);
  assert.ok(validateContract("FeedbackEvent", zero));
  assert.ok(validateContract("FeedbackEvent", negative));
  assert.equal(zero.results[0].values.reading.value, 0);
  assert.equal(negative.results[0].values.reading.value, -0.125);
  for (const value of [NaN, Infinity, -Infinity]) {
    zero.results[0].values.reading.value = value;
    assert.equal(validateContract("FeedbackEvent", zero), false);
  }
});
