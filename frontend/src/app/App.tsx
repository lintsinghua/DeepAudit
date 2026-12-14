import PageMeta from "@/components/layout/PageMeta";
import { Suspense, useState, type CSSProperties } from "react";
import { useTheme } from "next-themes";
import { useTranslation } from "react-i18next";
import { BrowserRouter, Routes, Route, Outlet } from "react-router-dom";
import { Toaster } from "sonner";
import Sidebar from "@/components/layout/Sidebar";
import routes from "./routes";
import { AuthProvider } from "@/shared/context/AuthContext";
import { ProtectedRoute } from "./ProtectedRoute";
import { AdminRoute } from "./AdminRoute";
import Login from "@/pages/Login";
import Register from "@/pages/Register";
import NotFound from "@/pages/NotFound";

function ThemeToaster() {
  const { resolvedTheme } = useTheme();
  return (
    <Toaster
      theme={resolvedTheme === "light" || resolvedTheme === "dark" ? resolvedTheme : "system"}
      position="bottom-right"
      richColors
      toastOptions={{
        className: "font-mono",
        style: {
          "--normal-bg": "var(--cyber-bg-elevated)",
          "--normal-text": "var(--cyber-text)",
          "--normal-border": "var(--cyber-border)",
          "--border-radius": "var(--radius)",
        } as CSSProperties,
      }}
    />
  );
}

function AppLayout() {
  const { t: translate } = useTranslation();
  const [collapsed, setCollapsed] = useState(false);

  return (
    <div className="min-h-screen gradient-bg">
      <Sidebar collapsed={collapsed} setCollapsed={setCollapsed} />
      <main
        className={`transition-all duration-300 min-h-screen ${collapsed ? "md:ml-20" : "md:ml-64"
          }`}
      >
        <Suspense fallback={<div role="status" className="p-6 text-muted-foreground">{translate("common:uiLoading")}</div>}>
          <Outlet />
        </Suspense>
      </main>
    </div>
  );
}

function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <ThemeToaster />
        <Routes>
          {/* Public Routes */}
          <Route path="/login" element={<><PageMeta titleKey="common:loginTitle" /><Login /></>} />
          <Route path="/register" element={<><PageMeta titleKey="common:registerTitle" /><Register /></>} />

          {/* Protected Routes */}
          <Route element={<ProtectedRoute />}>
            <Route element={<AppLayout />}>
              {routes.map((route) => (
                <Route
                  key={route.path}
                  path={route.path}
                  element={route.adminOnly
                    ? <AdminRoute><PageMeta titleKey={route.titleKey} />{route.element}</AdminRoute>
                    : <><PageMeta titleKey={route.titleKey} />{route.element}</>}
                />
              ))}
            </Route>
          </Route>

          {/* Catch all */}
          <Route path="*" element={<NotFound />} />
        </Routes>
      </BrowserRouter>
    </AuthProvider>
  );
}

export default App;
