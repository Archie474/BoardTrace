import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";
import { Ajv2020 } from "ajv/dist/2020.js";
import standalone from "ajv/dist/standalone/index.js";
import { _, stringify } from "ajv/dist/compile/codegen/index.js";
import { checkCalendarDate, checkModel } from "./src/contracts/checks.ts";
import { browserModels } from "./src/contracts/browser-models.ts";

function browserContracts() {
  const schemas = JSON.parse(readFileSync(new URL("../contracts/schemas/bundle.json", import.meta.url), "utf8"));
  const names = browserModels;
  const ajv = new Ajv2020({
    strict: true, strictRequired: false, inlineRefs: false, code: { esm: true, source: true, formats: _`formatTable` },
  });
  ajv.addFormat("date-time", { type: "string", validate: checkCalendarDate });
  ajv.addKeyword({
    keyword: "x-boardtrace-model",
    schemaType: "string",
    post: true,
    errors: false,
    code(context) {
      const { gen, data, schema } = context;
      const check = gen.scopeValue("func", { ref: checkModel, code: _`checkModel` });
      context.fail(_`!${check}(${stringify(schema)}, ${data})`);
    },
  });
  ajv.addSchema(schemas);

  const moduleId = "\0virtual:boardtrace-validators";
  return {
    name: "boardtrace-contracts",
    resolveId(id) {
      if (id === "virtual:boardtrace-validators") return moduleId;
    },
    load(id) {
      if (id !== moduleId) return;
      const refs = Object.fromEntries(names.map((name) => [`validate${name}`, `${schemas.$id}#/$defs/${name}`]));
      const imports = new Map();
      const code = standalone(ajv, refs).replace(/require\("([^"]+)"\)\.default/g, (_match, path) => {
        if (!imports.has(path)) imports.set(path, `runtime${imports.size}`);
        return imports.get(path);
      });
      return [
        'import { checkCalendarDate, checkModel } from "/src/contracts/checks.ts";',
        ...Array.from(imports, ([path, binding]) =>
          `import ${binding}Module from ${JSON.stringify(path + ".js")};
const ${binding} = typeof ${binding}Module === "function" ? ${binding}Module : ${binding}Module.default;`),
        'const formatTable = { "date-time": { validate: checkCalendarDate } };',
        code,
        `export default { ${names.map((name) => `${name}: validate${name}`).join(", ")} };`,
      ].join("\n");
    },
  };
}

const servicePort = Number(process.env.BOARDTRACE_BACKEND_PORT ?? 8765);
if (!Number.isInteger(servicePort) || servicePort < 1 || servicePort > 65535) throw new Error("Invalid service port");
const backend = `http://127.0.0.1:${servicePort}`;
const devOrigin = "http://127.0.0.1:5173";

export default defineConfig({
  plugins: [vue(), browserContracts()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    fs: {
      allow: [fileURLToPath(new URL(".", import.meta.url)), fileURLToPath(new URL("../contracts/", import.meta.url))],
    },
    proxy: {
      "/api/v1": {
        target: backend,
        changeOrigin: true,
        configure(proxy) {
          proxy.on("proxyReq", (outgoing, request) => {
            if (request.headers.origin === devOrigin) outgoing.setHeader("Origin", backend);
          });
        },
      },
    },
  },
});
