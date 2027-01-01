import "@/i18n";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { ThemeProvider } from "next-themes";
import "@/assets/styles/globals.css";
import App from "./App.tsx";
import { AppWrapper } from "@/components/layout/PageMeta";
import { ErrorBoundary } from "@/components/common/ErrorBoundary";
import { installDomPatch } from "@/shared/utils/domPatch";
import { applyFontPreference, getStoredFontPreference } from "@/shared/utils/fontPreference";
import "@/shared/utils/fetchWrapper"; // 初始化fetch拦截器
import { loadRuntimeConfig } from "@/shared/config/runtimeConfig";
import { apiClient } from "@/shared/api/serverClient";

async function main() {
  installDomPatch();
  applyFontPreference(getStoredFontPreference());
  apiClient.defaults.baseURL = await loadRuntimeConfig();
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      <ErrorBoundary>
        <ThemeProvider
          attribute="class"
          defaultTheme="dark"
          enableSystem
          disableTransitionOnChange={false}
        >
          <AppWrapper>
            <App />
          </AppWrapper>
        </ThemeProvider>
      </ErrorBoundary>
    </StrictMode>
  );
}

void main();
