import fs from "fs";
import path from "path";

const EXPORT_DIR = "/var/app/exports";
const PUBLIC_DIR = path.resolve("/var/app/public");

export function readExportArtifact(relPath: string): string {
  const target = path.join(EXPORT_DIR, relPath);
  return fs.readFileSync(target, "utf8");
}

export function readSafePublicAsset(assetName: string): Buffer {
  if (!/^[a-zA-Z0-9._-]+$/.test(assetName) || assetName.includes("..")) {
    throw new Error("Invalid asset name");
  }
  const resolved = path.resolve(PUBLIC_DIR, assetName);
  if (!resolved.startsWith(PUBLIC_DIR + path.sep)) {
    throw new Error("Path traversal blocked");
  }
  return fs.readFileSync(resolved);
}
