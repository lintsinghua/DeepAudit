export function cleanRelativePath(input: string): string {
  return input.replaceAll("../", "").replace(/^\/+/, "");
}
