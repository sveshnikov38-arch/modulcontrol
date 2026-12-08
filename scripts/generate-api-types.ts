#!/usr/bin/env bun
/**
 * W14-3 Block B (R-05-065): генерация TS-типов frontend из OpenAPI MODULCONTROL.
 *
 * Источник: /api/openapi.json живого backend (по умолчанию http://localhost:3010)
 * или изолированного контура — параметром --base URL (контракт R-05-064:
 * OpenAPI генерируется из кода FastAPI, поэтому типы не могут разойтись с backend).
 *
 * Результат: /home/z/my-project/src/lib/api-types.generated.ts
 *  - ADDITIVE-контракт: всё внутри `export namespace ApiTypes`, существующие
 *    ручные типы src/lib не трогаются и не перезаписываются;
 *  - файл начинается с маркера GENERATED — редактировать вручную нельзя.
 *
 * Использование:
 *   bun scripts/generate-api-types.ts                       # backend на :3010
 *   bun scripts/generate-api-types.ts --base http://127.0.0.1:41234
 *   bun scripts/generate-api-types.ts --out src/lib/api-types.generated.ts
 *
 * Если bunx openapi-typescript недоступен (нет сети) — используется встроенный
 * минимальный генератор интерфейсов из components.schemas (fallback, помечается
 * в шапке файла).
 */
import { spawnSync } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";

const args = process.argv.slice(2);
function argValue(flag: string): string | undefined {
  const i = args.indexOf(flag);
  return i >= 0 ? args[i + 1] : undefined;
}

const base = (argValue("--base") ?? "http://localhost:3010").replace(/\/$/, "");
const projectRoot = resolve(import.meta.dir, "..");
const outPath = resolve(projectRoot, argValue("--out") ?? "src/lib/api-types.generated.ts");
const openapiUrl = `${base}/api/openapi.json`;

const GENERATED_MARKER =
  "/* GENERATED FILE — не редактировать вручную. Источник: OpenAPI MODULCONTROL " +
  `(generate-api-types.ts, ${openapiUrl}). Обновление: bun scripts/generate-api-types.ts */\n`;

function fetchOpenapi(): unknown {
  const resp = spawnSync(["curl", "-fsSL", openapiUrl].join(" "), {
    shell: true,
    encoding: "utf8",
    timeout: 30_000,
  });
  if (resp.status !== 0 || !resp.stdout) {
    console.error(`FAIL: openapi.json недоступен по ${openapiUrl}: ${resp.stderr?.slice(0, 300)}`);
    process.exit(1);
  }
  return JSON.parse(resp.stdout);
}

/** Основной путь: bunx openapi-typescript (официальный кодоген). */
function generateWithOpenapiTypescript(specPath: string): string | null {
  const tmpOut = `${outPath}.tmp`;
  const res = spawnSync(
    `bunx openapi-typescript "${specPath}" -o "${tmpOut}" --export-type true`,
    { shell: true, encoding: "utf8", timeout: 120_000, cwd: projectRoot },
  );
  if (res.status !== 0) {
    console.error(`openapi-typescript недоступен/ошибся (${res.status}); fallback на минимальный генератор`);
    try {
      spawnSync(`rm -f "${tmpOut}"`, { shell: true });
    } catch {
      /* noop */
    }
    return null;
  }
  const generated = readFileSync(tmpOut, "utf8");
  spawnSync(`rm -f "${tmpOut}"`, { shell: true });
  return generated;
}

/** Fallback: минимальный генератор интерфейсов из components.schemas. */
function minimalGenerator(spec: any): string {
  const tsType = (s: any): string => {
    if (!s) return "unknown";
    if (s.$ref) return s.$ref.split("/").pop() ?? "unknown";
    if (Array.isArray(s.enum)) return s.enum.map((e: unknown) => JSON.stringify(e)).join(" | ");
    switch (s.type) {
      case "string":
        return s.format === "date-time" || s.format === "date" ? "string" : "string";
      case "integer":
      case "number":
        return "number";
      case "boolean":
        return "boolean";
      case "array":
        return `Array<${tsType(s.items)}>`;
      case "object":
      default: {
        if (s.properties) {
          const req: string[] = s.required ?? [];
          const fields = Object.entries(s.properties)
            .map(([k, v]: [string, any]) =>
              `  ${JSON.stringify(k)}${req.includes(k) ? "" : "?"}: ${tsType(v)};`)
            .join("\n");
          return `{\n${fields}\n}`;
        }
        return "Record<string, unknown>";
      }
    }
  };
  const schemas = spec?.components?.schemas ?? {};
  const lines: string[] = [];
  for (const [name, s] of Object.entries<any>(schemas)) {
    if (s?.type === "object" || s?.$ref || Array.isArray(s?.enum)) {
      lines.push(`export type ${name} = ${tsType(s)};`);
    }
  }
  const paths = spec?.paths ?? {};
  const pathLines = Object.entries<any>(paths).map(([p, ops]) => {
    const methods = Object.keys(ops).filter((m) => ["get", "post", "patch", "put", "delete"].includes(m));
    return `  ${JSON.stringify(p)}: ${methods.map((m) => JSON.stringify(m)).join(" | ")};`;
  });
  return [
    "// Fallback-генерация (bunx openapi-typescript недоступен): только components.schemas",
    "// + карта путей. Полные типы ответов — после появления сети (перегенерация тем же скриптом).",
    ...lines,
    "",
    "export interface ApiPaths {",
    ...pathLines,
    "}",
  ].join("\n");
}

function wrapNamespace(content: string): string {
  // Внутри namespace убираем префиксы export у верхнеуровневых деклараций —
  // namespace сам экспортирует всё содержимое (namespace ApiTypes.paths и т.д.).
  const inner = content.replace(/^export /gm, "");
  return `${GENERATED_MARKER}
// Контракт ADDITIVE: всё внутри namespace ApiTypes; ручные типы src/lib не затрагиваются.
export namespace ApiTypes {
${inner
  .split("\n")
  .map((l) => (l ? `  ${l}` : l))
  .join("\n")}
}
`;
}

const spec = fetchOpenapi() as any;
mkdirSync(dirname(outPath), { recursive: true });

// openapi-typescript умеет читать URL напрямую — но мы уже скачали spec;
// передаём через process substitution-free путь: stdin не поддержан, пишем temp.
const tmpSpec = `${outPath}.spec.json`;
writeFileSync(tmpSpec, JSON.stringify(spec));
let generated = generateWithOpenapiTypescript(tmpSpec);
let mode = "openapi-typescript";
if (generated === null) {
  generated = minimalGenerator(spec);
  mode = "fallback-minimal";
}
spawnSync(`rm -f "${tmpSpec}"`, { shell: true });

writeFileSync(outPath, wrapNamespace(generated));
const pathsCount = Object.keys(spec?.paths ?? {}).length;
const schemasCount = Object.keys(spec?.components?.schemas ?? {}).length;
console.log(`OK: ${outPath} (mode=${mode}, paths=${pathsCount}, schemas=${schemasCount})`);
