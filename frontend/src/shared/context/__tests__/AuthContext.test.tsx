import { act, render, renderHook, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { toast } from "sonner";
import { afterEach, expect, it, vi } from "vitest";
import { apiClient } from "@/shared/api/serverClient";
import Login from "@/pages/Login";
import i18n from "@/i18n";
import { AuthProvider, useAuth } from "../AuthContext";

afterEach(() => {
  localStorage.removeItem("access_token");
  sessionStorage.removeItem("access_token");
  vi.restoreAllMocks();
});

it.each([401, 403, 503, undefined])("handles profile validation status %s on startup", async status => {
  sessionStorage.setItem("access_token", "previous");
  vi.spyOn(apiClient, "get").mockRejectedValue({ isAxiosError: true, response: status && { status } });
  const { result } = renderHook(useAuth, { wrapper: AuthProvider });
  await waitFor(() => expect(result.current.isLoading).toBe(false));
  expect(result.current.isAuthenticated).toBe(false);
  expect(sessionStorage.getItem("access_token")).toBe(status === 401 || status === 403 ? null : "previous");
});

it("propagates a failed profile read, publishes only a validated session, and clears logs on logout", async () => {
  const profile = { id: "user", email: "user@example.org" };
  const get = vi.spyOn(apiClient, "get").mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce({ data: profile });
  const { result } = renderHook(useAuth, { wrapper: AuthProvider });
  await expect(result.current.login("candidate", true)).rejects.toThrow("offline");
  expect(localStorage.getItem("access_token")).toBeNull();
  expect(result.current.user).toBeNull();
  await act(async () => result.current.login("verified", true));
  expect(get).toHaveBeenLastCalledWith("/users/me", { headers: { Authorization: "Bearer verified" } });
  expect(result.current.user).toEqual(profile);
  expect(localStorage.getItem("access_token")).toBe("verified");
  localStorage.setItem("app_logs", "history");
  act(() => result.current.logout());
  expect(result.current.isAuthenticated).toBe(false);
  expect(localStorage.getItem("app_logs")).toBeNull();
  expect(localStorage.getItem("access_token")).toBeNull();
});

it("shows a profile error on sign-in and returns to the original search after a successful retry", async () => {
  vi.spyOn(apiClient, "post").mockResolvedValue({ data: { access_token: "candidate" } });
  vi.spyOn(apiClient, "get").mockResolvedValueOnce({ data: {} })
    .mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce({ data: { id: "user" } });
  const success = vi.spyOn(toast, "success");
  const error = vi.spyOn(toast, "error");
  function Destination() {
    const { pathname, search } = useLocation();
    return <p>{pathname + search}</p>;
  }
  render(<AuthProvider><MemoryRouter initialEntries={["/login?returnTo=%2Fprojects%3Fpage%3D2"]}
    future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
    <Routes><Route path="/login" element={<Login />} /><Route path="*" element={<Destination />} /></Routes>
  </MemoryRouter></AuthProvider>);
  const user = userEvent.setup();
  await user.type(screen.getByLabelText(i18n.t("auth:emailAddress")), "user@example.org");
  await user.type(screen.getByLabelText(i18n.t("auth:password")), "example");
  const submit = screen.getByRole("button", { name: i18n.t("auth:signIn") });
  await user.click(submit);
  expect(error).toHaveBeenCalledWith(i18n.t("auth:couldNotLoadAccount"));
  expect(success).not.toHaveBeenCalled();
  await user.click(submit);
  expect(await screen.findByText("/projects?page=2")).toBeVisible();
  expect(success).toHaveBeenCalledWith(i18n.t("auth:signedIn"));
});
