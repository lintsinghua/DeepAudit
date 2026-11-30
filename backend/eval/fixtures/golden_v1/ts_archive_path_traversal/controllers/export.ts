import { Request, Response } from "express";
import { cleanRelativePath } from "../utils/sanitizer";
import { readExportArtifact, readSafePublicAsset } from "../services/fs_helper";

export function downloadExportHandler(req: Request, res: Response): void {
  const requested = String(req.query.file || "");
  const cleaned = cleanRelativePath(requested);
  const content = readExportArtifact(cleaned);
  res.type("text/plain").send(content);
}

export function downloadPublicAssetHandler(req: Request, res: Response): void {
  const assetName = String(req.params.asset || "");
  const content = readSafePublicAsset(assetName);
  res.type("application/octet-stream").send(content);
}
