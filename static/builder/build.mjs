#!/usr/bin/env node
/**
 * Bundle SignOps visual builder → dist/builder.js (ESM) + dist/builder.css.
 * Forbids @usewaypoint/block-html via esbuild alias (never register Html block).
 */
import esbuild from "esbuild";
import { createHash } from "node:crypto";
import { copyFileSync, readFileSync, writeFileSync, mkdirSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.dirname(fileURLToPath(import.meta.url));
const srcEntry = path.join(root, "src", "index.jsx");
const outJs = path.join(root, "dist", "builder.js");
const outCss = path.join(root, "dist", "builder.css");
const srcCss = path.join(root, "src", "builder.css");

mkdirSync(path.join(root, "dist"), { recursive: true });

const srcHash = createHash("sha256").update(readFileSync(srcEntry)).digest("hex");

await esbuild.build({
  entryPoints: [srcEntry],
  bundle: true,
  format: "esm",
  platform: "browser",
  target: ["es2020"],
  outfile: outJs,
  minify: true,
  legalComments: "eof",
  jsx: "automatic",
  loader: { ".png": "file" },
  define: {
    "process.env.NODE_ENV": '"production"',
  },
  alias: {
    "@usewaypoint/block-html": path.join(root, "src", "stubs", "block-html.js"),
  },
  banner: {
    js: `/* SignOps visual builder. src/index.jsx sha256=${srcHash}; built by static/builder/build.mjs. Html block forbidden. */`,
  },
});

copyFileSync(srcCss, outCss);
console.log(`built ${path.relative(root, outJs)} (${readFileSync(outJs).length} bytes)`);
console.log(`built ${path.relative(root, outCss)} (${readFileSync(outCss).length} bytes)`);