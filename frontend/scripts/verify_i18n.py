"""Check both the locale catalogs and the TypeScript UI text. Run from any directory."""
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCALES = ROOT / "src/i18n/locales"
NAMESPACES = {"common", "auth", "dashboard", "projects", "audit", "agent", "rulesPrompts", "system"}


def read_catalog(language):
    entries = {}

    def visit(path, value):
        if isinstance(value, dict):
            for name, child in value.items():
                visit(f"{path}.{name}", child)
        elif isinstance(value, str) and value.strip():
            entries[path] = value
        else:
            raise ValueError(f"{language}/{path}: expected nonempty translation")

    files = list((LOCALES / language).glob("*.ts"))
    if {file.stem for file in files} - {"index"} != NAMESPACES:
        raise ValueError(f"{language}: expected all eight namespaces")
    for file in files:
        if file.stem != "index":
            body = file.read_text().strip().removeprefix("export default ").removesuffix(";")
            visit(file.stem, json.loads(body))
    return entries


zh, en = read_catalog("zh"), read_catalog("en")
if not zh or zh.keys() != en.keys():
    raise SystemExit(f"Locale key mismatch: {sorted(zh.keys() ^ en.keys())}")
for key in zh:
    if sorted(re.findall(r"{{(.*?)}}", zh[key])) != sorted(re.findall(r"{{(.*?)}}", en[key])):
        raise SystemExit(f"Interpolation mismatch: {key}")

# Parse with the project's TypeScript compiler so comments, JSX, regexes, and
# template expressions (including multiline literals) are classified correctly.
scanner = r"""
const fs = require("node:fs");
const ts = require("typescript");
for (const file of fs.readdirSync("src", {recursive: true}).sort()) {
  if (!/\.tsx?$/.test(file) || /(^|\/)(__tests__|test)(\/|$)|\.(test|spec)\.tsx?$/.test(file)
      || file.startsWith("i18n/locales/zh/") || file.endsWith("/testCodeSamples.ts")) continue;
  const source = ts.createSourceFile(file, fs.readFileSync("src/" + file, "utf8"), ts.ScriptTarget.Latest, true);
  function visit(node) {
    if (ts.isCallExpression(node) && node.expression.getText(source) === "console.log") return;
    if (typeof node.text === "string" && node !== source && /\p{Script=Han}/u.test(node.text)) {
      const line = source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1;
      console.error(file + ":" + line + ": " + node.text.trim().slice(0, 100));
      process.exitCode = 1;
    }
    ts.forEachChild(node, visit);
  }
  for (const error of source.parseDiagnostics) {
    console.error(file + ": " + ts.flattenDiagnosticMessageText(error.messageText, "\n"));
    process.exitCode = 1;
  }
  visit(source);
}
"""
status = subprocess.run(["node", "-e", scanner], cwd=ROOT).returncode
if status:
    raise SystemExit(status)
print(f"{len(zh)} keys in each language, matching placeholders, zero empty strings or hardcoded Chinese UI strings.")
