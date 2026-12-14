import type { MemberCandidate, MemberRole, ProjectMember } from "@/shared/types";
import { apiClient } from "./serverClient";

export async function getProjectMembers(projectId: string) {
  return (await apiClient.get<ProjectMember[]>(`/projects/${projectId}/members`)).data;
}

export async function getMemberCandidates(projectId: string, q: string) {
  return (await apiClient.get<MemberCandidate[]>(`/projects/${projectId}/member-candidates`, {
    params: { q, limit: 10 },
  })).data;
}

export async function addProjectMember(projectId: string, input: { role: MemberRole } & ({ user_id: string } | { email: string })) {
  return (await apiClient.post<ProjectMember>(`/projects/${projectId}/members`, input)).data;
}

export async function updateProjectMember(projectId: string, memberId: string, input: { role?: MemberRole; permissions?: string }) {
  return (await apiClient.put<ProjectMember>(`/projects/${projectId}/members/${memberId}`, input)).data;
}

export async function removeProjectMember(projectId: string, memberId: string) {
  return (await apiClient.delete<{ message: string }>(`/projects/${projectId}/members/${memberId}`)).data;
}
