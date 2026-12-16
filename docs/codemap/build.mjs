// Builds docs/codemap/codemap.html: the code base as one page a person can search, walk and click.
//
//   node docs/codemap/build.mjs [git ref]        (default: HEAD; run it from anywhere inside the repository)
//
// Everything on the page comes from the files at that commit (read through git, so nothing is checked out), except
// the words in guide.mjs: the problems, the journeys and the "take care" notes, written by hand. The build stops when
// guide.mjs names a file or a function that is no longer there, so those can't go stale without a word.
// Needs node 22 or later, git, and `npm install` done once in software/ui (its parser reads the TypeScript files).
import { execFileSync, spawnSync } from "node:child_process";
import { createRequire } from "node:module";
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { AREAS, CARE, JOURNEYS, PROBLEMS, SAY, WIRES, areaOf, groupOf } from "./guide.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, "..", "..");
const REF = process.argv[2] ?? "HEAD";
const BIG = { maxBuffer: 1 << 29, cwd: ROOT };
const git = (...a) => execFileSync("git", a, { ...BIG, encoding: "utf8" });

const require = createRequire(join(ROOT, "software/ui/package.json"));
let parseAst;
try {
  ({ parseAst } = await import(pathToFileURL(require.resolve("rolldown/parseAst")).href));
} catch {
  console.error("The TypeScript parser is missing: run `npm install` in software/ui first.");
  process.exit(1);
}

// ------------------------------------------------------------------ the files
const commit = git("rev-parse", REF).trim();
const date = git("show", "-s", "--format=%cs", commit).trim();
const all = git("ls-tree", "-r", "--name-only", commit).split("\n").filter(Boolean);
const CODE = /\.(py|ts|tsx|css|scad|mjs)$/;
const wanted = all.filter((p) => CODE.test(p) && !p.startsWith("docs/codemap/") && !p.endsWith(".d.ts"));

const batch = spawnSync("git", ["cat-file", "--batch"], { ...BIG, input: wanted.map((p) => `${commit}:${p}`).join("\n") + "\n" });
const text = new Map();
{
  let at = 0;
  for (const p of wanted) {
    const nl = batch.stdout.indexOf(10, at);
    const size = Number(batch.stdout.toString("utf8", at, nl).split(" ")[2]);
    text.set(p, batch.stdout.toString("utf8", nl + 1, nl + 1 + size).replace(/\r\n/g, "\n"));
    at = nl + 1 + size + 1;
  }
}
const isTest = (p) => p.startsWith("software/tests/") || /\.test\.tsx?$/.test(p);
const isMock = (p) => p.includes("/api/mock/");
const files = wanted.filter((p) => !isTest(p));
const tests = wanted.filter(isTest);
const known = new Set(wanted);

// how many commits touched each file
const churn = new Map();
for (const p of git("log", "--format=", "--name-only", commit).split("\n")) if (p) churn.set(p, (churn.get(p) ?? 0) + 1);
const commits = Number(git("rev-list", "--count", commit));

const lineAt = (src) => {
  const starts = [0];
  for (let i = 0; i < src.length; i++) if (src.charCodeAt(i) === 10) starts.push(i + 1);
  return (pos) => {
    let lo = 0, hi = starts.length - 1;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (starts[mid] <= pos) lo = mid;
      else hi = mid - 1;
    }
    return lo + 1;
  };
};

// ------------------------------------------------------------------ Python
/** The string literals of a Python file: neighbours joined as Python joins them, `{...}` of an f-string as "…". */
function pyStrings(src) {
  const out = [];
  const line = lineAt(src);
  let i = 0;
  let joinable = false; // the last thing seen was a string: another one right after it continues it
  let stmtStart = true; // a string that starts a statement is a docstring
  while (i < src.length) {
    const c = src[i];
    if (c === "#") {
      while (i < src.length && src[i] !== "\n") i++;
      continue;
    }
    if (c === "\n" || c === " " || c === "\t" || c === "\\") {
      if (c === "\n" && !joinable) stmtStart = /(^|[:\n])\s*$/.test(src.slice(Math.max(0, i - 200), i).replace(/#.*$/gm, "")) || stmtStart;
      i++;
      continue;
    }
    const m = /^([rRbBuUfF]{0,2})("""|'''|"|')/.exec(src.slice(i, i + 6));
    if (m && !/[A-Za-z0-9_]/.test(src[i - 1] ?? "")) {
      const start = i;
      const q = m[2];
      const f = /f/i.test(m[1]), raw = /r/i.test(m[1]);
      i += m[0].length;
      let s = "";
      while (i < src.length && !src.startsWith(q, i)) {
        if (src[i] === "\\" && !raw) {
          const e = src[i + 1];
          s += e === "n" || e === "t" || e === "\n" ? " " : e === "u" ? String.fromCharCode(parseInt(src.slice(i + 2, i + 6), 16)) : e;
          i += e === "u" ? 6 : 2;
        } else if (f && src[i] === "{" && src[i + 1] === "{") {
          s += "{";
          i += 2;
        } else if (f && src[i] === "{") {
          let d = 0;
          do {
            if (src[i] === "{") d++;
            if (src[i] === "}") d--;
            i++;
          } while (d > 0 && i < src.length);
          s += "…";
        } else s += src[i++];
      }
      i += q.length;
      const before = src.slice(0, start);
      const lineHead = before.slice(before.lastIndexOf("\n") + 1);
      const doc = q.length === 3 && lineHead.trim() === "";
      if (joinable && out.length) out[out.length - 1].s += s;
      else out.push({ s, line: line(start), doc });
      joinable = true;
      continue;
    }
    joinable = false;
    i++;
  }
  return out.filter((x) => !x.doc);
}

/** The text with strings and comments blanked (same length), so a word in a docstring is not read as code. */
function pyCode(src) {
  return src.replace(/("""|''')[\s\S]*?\1|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|#[^\n]*/g, (m) => m.replace(/[^\n]/g, " "));
}

const modPath = (mod) => {
  const base = "software/" + mod.replace(/\./g, "/");
  return known.has(base + ".py") ? base + ".py" : known.has(base + "/__init__.py") ? base + "/__init__.py" : null;
};

/** What a package passes on from its own files: name -> file ("from ohs.mesh import fill_holes" means mesh/holes.py). */
const passedOn = new Map();
function exportsOf(init) {
  if (!passedOn.has(init)) {
    const map = new Map();
    passedOn.set(init, map);
    const mod = init.replace(/^software\//, "").replace(/\/__init__\.py$/, "").replace(/\//g, ".");
    for (const m of pyCode(text.get(init)).matchAll(/^from[ \t]+(\.?)([\w.]*)[ \t]+import[ \t]+(\([^)]*\)|[^\n]*)/gm)) {
      const from = modPath(m[1] ? `${mod}.${m[2]}` : m[2]);
      if (from) for (const n of m[3].replace(/[()]/g, "").split(",")) map.set(n.trim().split(/\s+as\s+/).pop().trim(), from);
    }
  }
  return passedOn.get(init);
}

function pyImports(p, src) {
  const code = pyCode(src);
  const out = new Set();
  const pkg = p.replace(/^software\//, "").split("/").slice(0, -1);
  const add = (mod, names) => {
    let any = false;
    for (const n of names) {
      const sub = modPath(`${mod}.${n}`);
      if (sub) out.add(sub), (any = true);
    }
    const own = modPath(mod);
    if (own?.endsWith("__init__.py") && own !== p) for (const n of names) if (exportsOf(own).has(n)) out.add(exportsOf(own).get(n)), (any = true);
    if (own && !(any && own.endsWith("__init__.py") && names.every((n) => modPath(`${mod}.${n}`) || exportsOf(own).has(n)))) out.add(own);
  };
  for (const m of code.matchAll(/^[ \t]*from[ \t]+(\.*)([\w.]*)[ \t]+import[ \t]+(\([^)]*\)|[^\n]*)/gm)) {
    const up = m[1].length;
    const mod = up ? [...pkg.slice(0, pkg.length - (up - 1)), ...(m[2] ? [m[2]] : [])].join(".") : m[2];
    if (!/^ohs\b/.test(mod) && !/^tools\b/.test(mod) && !known.has(`software/tools/${mod}.py`)) continue;
    const names = m[3].replace(/[()]/g, "").split(",").map((s) => s.trim().split(/\s+as\s+/)[0].trim()).filter(Boolean);
    if (known.has(`software/tools/${mod}.py`)) out.add(`software/tools/${mod}.py`);
    else add(mod, names);
  }
  for (const m of code.matchAll(/^[ \t]*import[ \t]+([\w., \t]+)/gm))
    for (const part of m[1].split(",")) {
      const mod = part.trim().split(/\s+/)[0];
      if (/^ohs\b/.test(mod)) {
        const t = modPath(mod);
        if (t) out.add(t);
      } else if (known.has(`software/tools/${mod}.py`)) out.add(`software/tools/${mod}.py`);
    }
  out.delete(p);
  return [...out];
}

function pySymbols(src) {
  const code = pyCode(src).split("\n");
  const out = [];
  let cls = null;
  code.forEach((l, i) => {
    let m;
    if ((m = /^class\s+(\w+)/.exec(l))) out.push([(cls = m[1]), i + 1, "class"]);
    else if ((m = /^(?:async\s+)?def\s+(\w+)/.exec(l))) (cls = null), out.push([m[1], i + 1, "function"]);
    else if (cls && (m = /^ {4}(?:async\s+)?def\s+(\w+)/.exec(l)) && !/^__/.test(m[1])) out.push([`${cls}.${m[1]}`, i + 1, "method"]);
    else if (/^\S/.test(l) && !/^[@)\]}]/.test(l)) cls = null;
  });
  return out;
}

const sentences = (s) => {
  s = s
    .replace(/:(?:class|func|meth|mod|data|attr):`~?([^`]+)`/g, (_, x) => x.split(".").pop())
    .replace(/``?([^`]+)``?/g, "$1").replace(/\*\*?([^*]+)\*\*?/g, "$1").replace(/\s+/g, " ").trim()
    // the plans' own numbers say nothing to a newcomer
    .replace(/[,;]?\s*\b(?:docs\/)?[A-Z]+_(?:PLAN|API)(?:\.md)?\b[^()"”]*(?=\))/g, "").replace(/\s*\((?:[^()]|\([^()]*\))*\b[A-Z_]+_(?:PLAN|API)\b(?:[^()]|\([^()]*\))*\)/g, "").replace(/\b[A-Z_]+_PLAN [A-Z]\d+\w*: /g, "").replace(/\s*\(\s*(?:the\s*)?\)/g, "");
  return s.length <= 420 ? s : s.slice(0, 420).replace(/\s\S*$/, "") + " …";
};
const pyDoc = (src) => {
  const m = /^(?:#[^\n]*\n|\s)*r?"""([\s\S]*?)"""/.exec(src);
  return m ? sentences(m[1].trim().split(/\n\s*\n/)[0]) : "";
};

// ------------------------------------------------------------------ TypeScript
const walk = (node, fn, parent = null) => {
  if (!node || typeof node !== "object") return;
  if (Array.isArray(node)) return node.forEach((n) => walk(n, fn, parent));
  if (typeof node.type !== "string") return;
  if (fn(node, parent) === false) return;
  for (const k in node) if (k !== "type" && node[k] && typeof node[k] === "object") walk(node[k], fn, node);
};
const asts = new Map();
const astOf = (p) => {
  if (!asts.has(p)) asts.set(p, parseAst(text.get(p), { lang: p.endsWith(".tsx") ? "tsx" : "ts", sourceType: "module" }, p));
  return asts.get(p);
};
const tsPath = (from, spec) => {
  if (!spec.startsWith(".")) return null;
  const parts = [...from.split("/").slice(0, -1)];
  for (const s of spec.split("/")) s === ".." ? parts.pop() : s !== "." && parts.push(s);
  const b = parts.join("/");
  return [b, b + ".ts", b + ".tsx", b + "/index.ts", b.replace(/\.js$/, ".ts")].find((x) => known.has(x)) ?? null;
};
function tsImports(p) {
  const out = new Set();
  walk(astOf(p), (n) => {
    if (/^(Import|Export(Named|All))Declaration$/.test(n.type) && n.source) {
      const t = tsPath(p, n.source.value);
      if (t) out.add(t);
    } else if (n.type === "ImportExpression" && n.source?.value) {
      const t = tsPath(p, n.source.value);
      if (t) out.add(t);
    }
  });
  out.delete(p);
  return [...out];
}
function tsSymbols(p) {
  const src = text.get(p);
  const line = lineAt(src);
  const out = [];
  for (let n of astOf(p).body) {
    if (/^Export(Named|Default)Declaration$/.test(n.type) && n.declaration) n = n.declaration;
    if ((n.type === "FunctionDeclaration" || n.type === "ClassDeclaration") && n.id) out.push([n.id.name, line(n.start), n.type === "ClassDeclaration" ? "class" : "function"]);
    if (n.type === "VariableDeclaration")
      for (const d of n.declarations) {
        const t = d.init?.type ?? "";
        if (d.id.name && (/Function|Call|Object/.test(t) || /^[A-Z_]+$/.test(d.id.name))) out.push([d.id.name, line(d.start), /Function/.test(t) ? "function" : "value"]);
      }
  }
  return out;
}
const tsDoc = (src) => {
  const m = /^(?:\s|\/\/[^\n]*\n)*(?:import[^\n]*\n|\s)*\/\*\*([\s\S]*?)\*\//.exec(src);
  return m ? sentences(m[1].replace(/^\s*\* ?/gm, "").trim().split(/\n\s*\n/)[0]) : "";
};
function tsStrings(p) {
  const src = text.get(p);
  const line = lineAt(src);
  const out = [];
  const tpl = (n) => n.quasis.map((q) => q.value.cooked ?? "").join("…");
  walk(astOf(p), (n, up) => {
    if (n.type === "JSXAttribute" && /^(className|d|style|points|viewBox)$/.test(n.name?.name ?? "")) return false;
    if (/^Import|^ExportAll|^TS/.test(n.type) && !/^TS(As|NonNull|Satisfies)/.test(n.type)) return false;
    if (n.type === "CallExpression" && /^(cn|clsx)$/.test(n.callee?.name ?? "")) return false;
    if (n.type === "JSXElement" || n.type === "JSXFragment") {
      const s = n.children.map((c) => (c.type === "JSXText" ? c.value : c.type === "JSXExpressionContainer" ? (typeof c.expression?.value === "string" ? c.expression.value : "…") : inner(c))).join("");
      if (n.children.some((c) => c.type === "JSXText" && /[A-Za-z]{2}/.test(c.value))) out.push({ s, line: line(n.start) });
    } else if (n.type === "Literal" && typeof n.value === "string") out.push({ s: n.value, line: line(n.start) });
    else if (n.type === "TemplateLiteral") out.push({ s: tpl(n), line: line(n.start) });
  });
  function inner(c) {
    return c.children ? c.children.map((k) => (k.type === "JSXText" ? k.value : inner(k))).join("") : "";
  }
  return out;
}

// ------------------------------------------------------------------ everything else
const scadSymbols = (src) => [...src.matchAll(/^[ \t]*module\s+(\w+)/gm)].map((m) => [m[1], lineAt(src)(m.index), "module"])
  .concat([...src.matchAll(/^(\w+)\s*=/gm)].map((m) => [m[1], lineAt(src)(m.index), "value"]));
const headDoc = (src) => {
  const m = /^\s*(?:\/\*([\s\S]*?)\*\/|((?:\/\/[^\n]*\n)+))/.exec(src);
  return m ? sentences((m[1] ?? m[2].replace(/^\/\/+ ?/gm, "")).replace(/[=\-*]{4,}/g, "").trim().split(/\n\s*\n/)[0]) : "";
};

const DB = files.map((p) => {
  const src = text.get(p);
  const py = p.endsWith(".py"), ts = /\.tsx?$/.test(p), scad = p.endsWith(".scad");
  return {
    p,
    n: src.split("\n").length - (src.endsWith("\n") ? 1 : 0),
    c: churn.get(p) ?? 0,
    d: py ? pyDoc(src) : ts ? tsDoc(src) : headDoc(src),
    uses: py ? pyImports(p, src) : ts ? tsImports(p) : [],
    sym: py ? pySymbols(src) : ts ? tsSymbols(p) : scad ? scadSymbols(src) : [],
  };
}).filter((f) => f.n > 2);
const byPath = new Map(DB.map((f, i) => [f.p, i]));

// ------------------------------------------------------------------ the engine's addresses (REST) and who calls them
const APP = "software/ohs/server/app.py", STUDIO = "software/ohs/server/studio.py", HTTP = "software/ui/src/api/http.ts";
const classFile = new Map();
for (const f of DB) if (f.p.startsWith("software/ohs/server/")) for (const [s, , k] of f.sym) if (k === "class") classFile.set(s, f.p);
const studioAttr = new Map([...text.get(STUDIO).matchAll(/self\.(\w+)\s*(?::[^=\n]+)?=\s*(\w+)\(/g)].filter((m) => classFile.has(m[2])).map((m) => [m[1], m[2]]));
const app = text.get(APP);
const varClass = new Map([["st", "Studio"]]);
for (const m of app.matchAll(/^ {4}(\w+)\s*=\s*(\w+)\(/gm)) if (classFile.has(m[2])) varClass.set(m[1], m[2]);
for (const m of app.matchAll(/^ {4}(\w+)\s*=\s*st\.(\w+)\s*(?:#.*)?$/gm)) if (studioAttr.has(m[2])) varClass.set(m[1], studioAttr.get(m[2]));
const symLine = (p, name) => DB[byPath.get(p)]?.sym.find((s) => s[0] === name)?.[1];

const appLine = lineAt(app);
const routes = [];
// an address is a text, or a name that holds one with more after it: @app.get(fpath + "/relate")
const appVar = new Map();
for (const m of app.matchAll(/^ {4}(\w+)\s*=\s*(?:(\w+)\s*\+\s*)?"(\/[^"]*)"/gm)) appVar.set(m[1], (m[2] ? (appVar.get(m[2]) ?? "") : "") + m[3]);
const deco = [...app.matchAll(/^ {4}@app\.(get|post|put|patch|delete|websocket)\(\s*(?:(\w+)(?:\s*\+\s*)?)?(?:"([^"]+)")?/gm)]
  .map((m) => ({ 1: m[1], 2: (m[2] ? (appVar.get(m[2]) ?? `?${m[2]}`) : "") + (m[3] ?? ""), index: m.index }));
for (const m of deco) if (!m[2].startsWith("/")) console.warn("address not understood:", m[1], m[2]);
deco.forEach((m, i) => {
  const end = deco[i + 1]?.index ?? app.length;
  const body = pyCode(app.slice(m.index, end));
  const goes = [];
  const push = (cls, meth) => {
    const p = classFile.get(cls), l = p && symLine(p, `${cls}.${meth}`);
    if (l && !goes.some((g) => g[1] === `${cls}.${meth}`)) goes.push([byPath.get(p), `${cls}.${meth}`, l]);
  };
  for (const g of body.matchAll(/\b(\w+)\.(\w+)(?:\.(\w+))?\(/g)) {
    if (g[1] === "st" && g[3] && studioAttr.has(g[2])) push(studioAttr.get(g[2]), g[3]);
    else if (varClass.has(g[1]) && !g[3]) push(varClass.get(g[1]), g[2]);
  }
  const why = /"""([\s\S]*?)"""/.exec(app.slice(m.index, end));
  routes.push({ m: m[1] === "websocket" ? "LIVE" : m[1].toUpperCase(), p: m[2], l: appLine(m.index + 4), goes, d: why ? sentences(why[1].split(/\n\s*\n/)[0]) : "", ui: [], t: [] });
});

// http.ts: every method of `api`, with the address it calls
const shape = (p) => p.split("?")[0].split("/").filter(Boolean).map((s) => (/^\{.*\}$|^…$/.test(s) ? "*" : s));
const fits = (a, b) => a.length === b.length && a.every((s, i) => s === b[i] || s === "*" || b[i] === "*" || (s.includes("…") && b[i].includes("{")));
const httpLine = lineAt(text.get(HTTP));
const apiMethods = [];
walk(astOf(HTTP), (n) => {
  if (n.type !== "VariableDeclarator" || n.id.name !== "api") return;
  for (const prop of n.init.properties) {
    const name = prop.key?.name;
    if (!name) continue;
    const verbs = new Set(), paths = new Set();
    const str = (x) => {
      if (x.type === "Literal") return String(x.value);
      if (x.type === "TemplateLiteral") return x.quasis.map((q, i) => (q.value.cooked ?? "") + (i < x.expressions.length ? str(x.expressions[i]) : "")).join("");
      if (x.type === "CallExpression" && x.callee.name === "scanPath") return "/api/projects/…/scans/…";
      if (x.type === "CallExpression" && x.callee.name === "enc") return "…";
      return "?"; // a query or an ending chosen at run time: the address is what comes before it
    };
    walk(prop.value, (k, up) => {
      if (k.type === "CallExpression" && /^(get|post|patch|put|del|delJson)$/.test(k.callee.name ?? "")) verbs.add({ del: "DELETE", delJson: "DELETE" }[k.callee.name] ?? k.callee.name.toUpperCase());
      if (k.type === "CallExpression" && k.callee.name === "send" && k.arguments[0]?.value) verbs.add(k.arguments[0].value);
      if ((k.type === "TemplateLiteral" || (k.type === "Literal" && typeof k.value === "string")) && str(k).startsWith("/api/")) {
        paths.add(str(k));
        return false;
      }
    });
    apiMethods.push({ name, line: httpLine(prop.start), verbs, paths: [...paths] });
  }
});
const callers = new Map();
for (const f of DB) if (f.p.startsWith("software/ui/src/") && !isMock(f.p) && f.p !== HTTP)
  for (const m of text.get(f.p).matchAll(/\bapi\s*\.\s*(\w+)\b/g)) {
    const l = lineAt(text.get(f.p))(m.index);
    (callers.get(m[1]) ?? callers.set(m[1], new Map()).get(m[1])).set(byPath.get(f.p), l);
  }
for (const a of apiMethods)
  for (const r of routes) {
    if (a.verbs.size && !a.verbs.has(r.m)) continue;
    if (!a.verbs.size && r.m !== "GET") continue;
    if (a.paths.some((p) => [p, p + ".json", p + ".bin"].some((x) => fits(shape(x), shape(r.p))))) r.ui.push([a.name, a.line, [...(callers.get(a.name) ?? [])]]);
  }

// ------------------------------------------------------------------ the tests
const T = tests.map((p) => {
  const src = text.get(p), py = p.endsWith(".py");
  return { p, src, uses: py ? pyImports(p, src) : tsImports(p), slow: /mark\.slow/.test(src) };
});
const tIndex = new Map(T.map((t, i) => [t.p, i]));
// a test that asks the engine over its addresses covers the code behind them
for (const r of routes) {
  const segs = shape(r.p);
  const tail = segs.slice(segs.lastIndexOf("*") + 1).join("/");
  if (!tail) continue;
  const rx = new RegExp(`/${tail.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}["'?\`]`);
  const verb = r.m === "LIVE" ? /ws/ : new RegExp(`\\.${r.m.toLowerCase()}\\(|["']${r.m}["']|_${r.m.toLowerCase()}\\b|\\b${r.m.toLowerCase()}\\(`);
  T.forEach((t, i) => t.p.endsWith(".py") && rx.test(t.src) && verb.test(t.src) && r.t.push(i));
}
/** Tests to run after a change to a file, the nearest first: named after it, then importing it, then through its addresses. */
const testsOf = DB.map((f, fi) => {
  const score = new Map();
  const bump = (i, s) => score.set(i, (score.get(i) ?? 0) + s);
  const words = f.p.replace(/^software\/(ohs|ui\/src|tools)\//, "").replace(/\.\w+$/, "").split(/[/_]/).filter((w) => w !== "init" && w);
  T.forEach((t, i) => {
    const name = t.p.split("/").pop().replace(/^test_|(\.test)?\.\w+$/g, "");
    if (t.p.endsWith(".ts") && t.p.replace(".test.ts", ".ts") === f.p) bump(i, 20);
    if (t.uses.includes(f.p)) {
      const tw = name.split("_");
      bump(i, 2 + 4 * words.filter((w) => tw.includes(w) || tw.includes(w + "s")).length - Math.min(1.5, t.uses.length / 12));
    } else if (f.p === "firmware/main.py" || f.p === "firmware/lsm6dsox.py") {
      if (name.startsWith("firmware")) bump(i, 8);
    } else if (f.p.startsWith("software/ohs/server/") && name.startsWith("server") && words.slice(1).some((w) => w.length > 3 && name.split("_").some((n) => n === w || w.startsWith(n) && n.length > 3))) bump(i, 5);
  });
  if (f.p !== APP && f.p.startsWith("software/ohs/server/")) for (const r of routes) if (r.goes.some((g) => g[0] === fi)) for (const i of r.t) if (score.has(i)) bump(i, 0.3); else score.set(i, 0.5);
  return [...score].sort((a, b) => b[1] - a[1] || a[0] - b[0]).slice(0, 14).map(([i, s]) => [i, s >= 5 ? 2 : T[i].uses.includes(f.p) ? 1 : 0]);
});

// ------------------------------------------------------------------ the words the app says
const clean = (s) => s.replace(/\s+/g, " ").replace(/(…\s*)+…/g, "…").trim();
const isWords = (s) => {
  if (s.length < 14 || s.length > 1200) return false;
  const w = s.split(" ");
  if (w.length < 3) return false;
  const plain = w.filter((x) => /^[("“'‘]*[A-Za-z][A-Za-z'’]*[)"”'’.,:;!?…]*$/.test(x)).length;
  return plain >= 3 && plain / w.length > 0.6 && !/^(select|https?:|data:)/.test(s) && !/\b(px-|py-|text-fg|flex |bg-)/.test(s);
};
const words = [];
const seen = new Set();
for (const f of DB) {
  if (isMock(f.p) || f.p.startsWith("software/tools/") || f.p.startsWith("software/packaging/") || !/\.(py|tsx?)$/.test(f.p)) continue;
  const found = f.p.endsWith(".py") ? pyStrings(text.get(f.p)) : tsStrings(f.p);
  for (const { s, line } of found) {
    const t = clean(s).slice(0, 260);
    if (!isWords(t) || seen.has(f.p + t)) continue;
    seen.add(f.p + t);
    words.push([byPath.get(f.p), line, t]);
  }
}

// ------------------------------------------------------------------ the hand-written guide, checked against the code
const bad = [];
const full = (p) => (p.startsWith("ohs/") ? "software/" + p : p.startsWith("ui/") ? "software/ui/src/" + p.slice(3) : p);
const place = (ref, where) => {
  const [p0, name] = ref.split("#");
  const p = full(p0), i = byPath.get(p);
  if (i === undefined) return bad.push(`${where}: no file ${p}`), [0, "", 1];
  if (!name) return [i, "", 1];
  const l = symLine(p, name);
  if (!l) return bad.push(`${where}: ${p} has no ${name}`), [i, name, 1];
  return [i, name, l];
};
const guideFiles = new Set(all);
const problems = PROBLEMS.map((q) => {
  for (const [d] of q.docs ?? []) if (!guideFiles.has(d.split("#")[0])) bad.push(`${q.id}: no page ${d}`);
  return { ...q, look: q.look.map(([r, why]) => [...place(r, q.id), why]), tests: q.tests.map((t) => {
    const p = t.startsWith("ui/") ? full(t) : `software/tests/${t}.py`;
    if (!tIndex.has(p)) bad.push(`${q.id}: no test ${p}`);
    return tIndex.get(p) ?? 0;
  }) };
});
const journeys = JOURNEYS.map((j) => ({ ...j, stops: j.stops.map(([t, r, why]) => [t, ...place(r, j.id), why]) }));
const care = {};
for (const [p, note] of Object.entries(CARE)) care[place(p, "CARE")[0]] = note;
const say = new Map(Object.entries(SAY).map(([p, s]) => [place(p, "SAY")[0], s]));
const wires = WIRES.map(([a, b, how]) => [place(a, "WIRES")[0], place(b, "WIRES")[0], how]);
if (bad.length) {
  console.error("guide.mjs names things that are not in the code:\n  " + bad.join("\n  "));
  process.exit(1);
}

// ------------------------------------------------------------------ the page
const data = {
  commit, date, commits, repo: "https://github.com/jessiepullaro414/openhandscan",
  areas: AREAS,
  files: DB.map((f, i) => [f.p, f.n, f.c, areaOf(f.p), groupOf(f.p), f.d || say.get(i) || "", f.uses.map((u) => byPath.get(u)).filter((x) => x !== undefined), f.sym, testsOf[i]]),
  tests: T.map((t) => [t.p, t.slow ? 1 : 0]),
  routes: routes.map((r) => [r.m, r.p, r.l, r.goes, r.ui, r.t.slice(0, 8), r.d]),
  words, problems, journeys, care, wires,
  app: byPath.get(APP), http: byPath.get(HTTP),
};
const json = JSON.stringify(data).replace(/</g, "\\u003c").replace(/\u2028|\u2029/g, " ");
const page = readFileSync(join(HERE, "template.html"), "utf8").replace("/*DATA*/null", () => json);
writeFileSync(join(HERE, "codemap.html"), page);
const noUi = routes.filter((r) => r.m !== "LIVE" && !r.ui.length).map((r) => `${r.m} ${r.p}`);
console.log(`${DB.length} files, ${T.length} test files, ${routes.length} addresses, ${words.length} messages, ${problems.length} problems, at ${commit.slice(0, 7)} (${date})`);
console.log(`page: ${(page.length / 1024).toFixed(0)} KB; addresses no page calls: ${noUi.length}; without a manager: ${routes.filter((r) => !r.goes.length).length}; files without a test: ${testsOf.filter((t) => !t.length).length}`);
if (process.env.CODEMAP_VERBOSE) console.log(noUi.join("\n"));
