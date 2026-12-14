import type { UserRecord } from "@/shared/types";
import { apiClient } from "./serverClient";

export interface UserFilters {
  skip?: number;
  limit?: number;
  search?: string;
  role?: UserRecord["role"];
  is_active?: boolean;
}

export interface UserPage {
  users: UserRecord[];
  total: number;
  skip: number;
  limit: number;
}

export interface CreateUserInput {
  email: string;
  full_name: string;
  password: string;
  phone?: string;
  role: UserRecord["role"];
  is_active?: boolean;
}

export async function getUsers(params: UserFilters = {}) {
  return (await apiClient.get<UserPage>("/users/", { params })).data;
}

export async function createUser(input: CreateUserInput) {
  return (await apiClient.post<UserRecord>("/users/", input)).data;
}

export async function updateUser(id: string, input: Partial<CreateUserInput>) {
  return (await apiClient.put<UserRecord>(`/users/${id}`, input)).data;
}

export async function toggleUserStatus(id: string) {
  return (await apiClient.post<UserRecord>(`/users/${id}/toggle-status`)).data;
}

export async function deleteUser(id: string, reassignTo?: string) {
  const path = `/users/${id}`;
  const response = reassignTo
    ? await apiClient.delete<{ message: string }>(path, { params: { reassign_to: reassignTo } })
    : await apiClient.delete<{ message: string }>(path);
  return response.data;
}
