const fallbackBaseUrl = import.meta.env.VITE_API_BASE_URL || "/api/v1";
export let apiBaseUrl: string = fallbackBaseUrl;

export async function loadRuntimeConfig(): Promise<string> {
  if (!import.meta.env.PROD || import.meta.env.MODE === "test") return fallbackBaseUrl;
  const controller = new AbortController();
  const deadline = setTimeout(() => controller.abort(), 5000);
  try {
    const response = await fetch("/runtime-config.json", { cache: "no-store", signal: controller.signal });
    const config = response.ok ? await response.json() : null;
    apiBaseUrl = typeof config?.apiBaseUrl === "string" && config.apiBaseUrl.trim()
      ? config.apiBaseUrl.trim() : fallbackBaseUrl;
  } catch {
    apiBaseUrl = fallbackBaseUrl;
  } finally {
    clearTimeout(deadline);
  }
  return apiBaseUrl;
}
