import i18n from "@/i18n";
import { useState, useLayoutEffect, useCallback, useRef } from "react";
import { api } from "@/shared/config/database";
import type { Project } from "@/shared/types";
import { getZipFileInfo, type ZipFileMeta } from "@/shared/utils/zipStorage";
import { validateZipFile } from "@/features/projects/services/repoZipScan";
import { isZipProject } from "@/shared/utils/projectUtils";
import { toast } from "sonner";

export function useZipFile(project: Project | undefined, branch: string) {
  const [zipFile, setZipFile] = useState<File | null>(null);
  const [loading, setLoading] = useState(false);
  const [storedZipInfo, setStoredZipInfo] = useState<ZipFileMeta | null>(null);
  const [useStoredZip, setUseStoredZip] = useState(true);
  const zipProjectId = project && isZipProject(project) ? project.id : undefined;
  const sourceVersion = useRef(0);

  useLayoutEffect(() => {
    const version = ++sourceVersion.current;
    setZipFile(null);
    setStoredZipInfo(null);
    setUseStoredZip(false);
    setLoading(!!zipProjectId);
    if (zipProjectId) {
      getZipFileInfo(zipProjectId).then(info => {
        if (version !== sourceVersion.current) return;
        setStoredZipInfo(info);
        setUseStoredZip(info.has_file);
      }).catch(error => {
        if (version === sourceVersion.current) console.error("Could not check ZIP file:", error);
      }).finally(() => {
        if (version === sourceVersion.current) setLoading(false);
      });
    }
    return () => { sourceVersion.current++; };
  }, [zipProjectId, branch]);

  const handleFileSelect = useCallback(
    (file: File | null, inputElement?: HTMLInputElement) => {
      if (!file) {
        setZipFile(null);
        return;
      }

      const validation = validateZipFile(file);
      if (!validation.valid) {
        toast.error(validation.error || i18n.t("common:invalidFile"));
        if (inputElement) inputElement.value = "";
        return;
      }

      setZipFile(file);
      const sizeText = formatFileSize(file.size);
      toast.success(i18n.t("audit:selectedFile", { name: file.name, sizeText }));
    },
    []
  );

  async function uploadSelectedFile() {
    if (!zipProjectId || !zipFile) return;
    const version = sourceVersion.current;
    const info = await api.uploadProjectZip(zipProjectId, zipFile);
    if (version !== sourceVersion.current) return;
    setStoredZipInfo({ ...info, has_file: true });
    setZipFile(null);
    setUseStoredZip(true);
  }

  const switchToUpload = useCallback(() => {
    setUseStoredZip(false);
  }, []);

  const switchToStored = useCallback(() => {
    setUseStoredZip(true);
    setZipFile(null);
  }, []);

  return {
    zipFile,
    loading,
    storedZipInfo,
    useStoredZip,
    handleFileSelect,
    uploadSelectedFile,
    switchToUpload,
    switchToStored,
  };
}

export function formatFileSize(bytes: number): string {
  if (bytes >= 1024 * 1024) {
    return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
  }
  return `${(bytes / 1024).toFixed(2)} KB`;
}
