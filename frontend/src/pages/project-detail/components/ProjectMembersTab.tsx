import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { AxiosError } from "axios";
import { UserMinus, UserPlus, Users } from "lucide-react";
import { toast } from "sonner";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog";
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { uiLocale } from "@/i18n";
import { addProjectMember, getMemberCandidates, getProjectMembers, removeProjectMember, updateProjectMember } from "@/shared/api/members";
import { useAuth } from "@/shared/context/AuthContext";
import { DEFAULT_CONFIG, PROJECT_ROLES } from "@/shared/constants";
import { useAsync } from "@/shared/hooks/useAsync";
import { useDebounce } from "@/shared/hooks/useDebounce";
import type { MemberCandidate, MemberRole, Project, ProjectMember } from "@/shared/types";
import { getProjectCapabilities, getProjectRole, projectRoleLabels } from "@/shared/utils/permissions";

function Identity({ person, id }: { person?: MemberCandidate | null; id: string }) {
  const name = person?.full_name || person?.email || id;
  return <div className="flex min-w-0 flex-1 items-center gap-3">
    <Avatar className="size-9">
      <AvatarImage src={person?.avatar_url ?? undefined} alt="" />
      <AvatarFallback className="bg-primary/10 text-primary">{name.charAt(0).toUpperCase()}</AvatarFallback>
    </Avatar>
    <div className="min-w-0 text-left">
      <p className="break-words text-sm font-semibold">{name}</p>
      {person?.full_name && person.email && <p className="break-all text-xs text-muted-foreground">{person.email}</p>}
    </div>
  </div>;
}

function MemberRoleSelect({ roles, label, value, onChange, disabled }: {
  roles: MemberRole[]; label: string; value: MemberRole; onChange: (role: MemberRole) => void; disabled: boolean;
}) {
  const { t } = useTranslation();
  return <Select value={value} onValueChange={onChange} disabled={disabled}>
    <SelectTrigger aria-label={label} className="cyber-input h-10 w-40"><SelectValue /></SelectTrigger>
    <SelectContent className="cyber-dialog">
      {roles.map(role => <SelectItem key={role} value={role}>{t(projectRoleLabels[role])}</SelectItem>)}
    </SelectContent>
  </Select>;
}

function AddMemberDialog({ projectId, roles, busy, close, add }: {
  projectId: string; roles: MemberRole[]; busy: boolean; close: () => void;
  add: (input: Parameters<typeof addProjectMember>[1]) => void;
}) {
  const { t } = useTranslation();
  const [role, setRole] = useState<MemberRole>("member");
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<MemberCandidate | null>(null);
  const [candidates, setCandidates] = useState<MemberCandidate[] | null>(null);
  const [failed, setFailed] = useState(false);
  const term = query.trim();
  const search = useDebounce(term, DEFAULT_CONFIG.DEBOUNCE_DELAY);
  const emailValid = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(term);

  useEffect(() => {
    setCandidates(null);
    setFailed(false);
    if (selected || term !== search || Array.from(search).length < 2 || search.length > 100) return;
    let active = true;
    void getMemberCandidates(projectId, search)
      .then(users => { if (active) setCandidates(users); })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [projectId, search, term, selected]);

  return <Dialog open onOpenChange={close}>
    <DialogContent className="cyber-dialog max-h-[90dvh] w-[calc(100%-2rem)] overflow-y-auto motion-reduce:animate-none" aria-describedby={undefined}>
      <form className="space-y-5" onSubmit={e => {
        e.preventDefault();
        if (selected) add({ user_id: selected.id, role });
        else if (emailValid) add({ email: term, role });
      }}>
        <DialogHeader><DialogTitle>{t("projects:addMember")}</DialogTitle></DialogHeader>
        <div className="space-y-3 px-6">
          <Input aria-label={t("projects:memberQuery")} placeholder={t("projects:memberQuery")} className="cyber-input"
            autoComplete="off" value={query} onChange={event => { setQuery(event.target.value); setSelected(null); }} />
          {failed && <p role="alert" className="text-sm text-destructive">{t("projects:candidateLoadFailed")}</p>}
          {candidates?.length === 0 && !emailValid && <p role="status" className="text-sm text-muted-foreground">{t("projects:noMatches")}</p>}
          {candidates && candidates.length > 0 && <div className="max-h-52 divide-y divide-border overflow-y-auto rounded-md border border-border">
            {candidates.map(candidate => <button key={candidate.id} type="button"
              className="flex w-full p-3 hover:bg-muted focus-visible:bg-primary/10 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary motion-safe:transition-colors"
              onClick={() => {
                setSelected(candidate);
                setQuery(candidate.email || candidate.full_name || candidate.id);
              }}>
              <Identity person={candidate} id={candidate.id} />
            </button>)}
          </div>}
          <div className="flex items-center justify-between gap-2">
            <Label>{t("projects:memberRole")}</Label>
            <MemberRoleSelect roles={roles} label={t("projects:memberRole")} value={role} onChange={setRole} disabled={busy} />
          </div>
        </div>
        <DialogFooter>
          <Button type="button" variant="outline" className="cyber-btn-outline" disabled={busy} onClick={close}>{t("common:cancel")}</Button>
          <Button type="submit" className="cyber-btn-primary" disabled={busy || (!selected && !emailValid)}>{t("projects:addMember")}</Button>
        </DialogFooter>
      </form>
    </DialogContent>
  </Dialog>;
}

export function ProjectMembersTab({ project }: { project: Project }) {
  const { t } = useTranslation();
  const { user } = useAuth();
  const canManage = getProjectCapabilities(project, user).can_manage_members;
  const actor = getProjectRole(project, user);
  const canAssignAdmin = actor === PROJECT_ROLES.OWNER || actor === "system_admin";
  const roles: MemberRole[] = [PROJECT_ROLES.MEMBER, PROJECT_ROLES.VIEWER];
  if (canAssignAdmin) roles.unshift(PROJECT_ROLES.ADMIN);
  const { data: members, loading, error, refetch } = useAsync(() => getProjectMembers(project.id), [project.id]);
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState<ProjectMember | null>(null);
  const [busy, setBusy] = useState(false);
  const canModify = (member: ProjectMember) => canManage && member.user_id !== project.owner_id &&
    (member.role !== "admin" || canAssignAdmin);
  const name = (member: ProjectMember) => member.user?.email || member.user?.full_name || member.user_id;

  async function change(request: () => Promise<unknown>, message: string) {
    if (busy || !canManage) return;
    setBusy(true);
    try {
      await request();
      setAdding(false);
      setRemoving(null);
      toast.success(t(message));
      await refetch();
    } catch (error) {
      const detail = (error as AxiosError<{ detail?: string }>).response?.data?.detail;
      toast.error(typeof detail === "string" ? detail : t("projects:memberActionFailed"));
    } finally {
      setBusy(false);
    }
  }

  return <section className="cyber-card p-0">
    <div className="cyber-card-header justify-between">
      <h3 className="section-title flex items-center gap-2"><Users className="size-5 text-primary" />{t("projects:members")}</h3>
      {canManage && <Button size="sm" className="cyber-btn-primary" disabled={busy} onClick={() => setAdding(true)}>
        <UserPlus />{t("projects:addMember")}
      </Button>}
    </div>
    <ul className="divide-y divide-border" aria-busy={loading}>
      <li className="flex items-center gap-3 p-4">
        <Identity person={project.owner} id={project.owner_id} />
        <Badge className="cyber-badge-primary">{t(projectRoleLabels.owner)}</Badge>
      </li>
      {members?.map(member => (
        <li key={member.id} className="flex flex-wrap items-center gap-3 p-4 hover:bg-muted/40 motion-safe:transition-colors">
          <div className="min-w-0 basis-full sm:flex-1"><Identity person={member.user} id={member.user_id} /></div>
          <span className="text-xs text-muted-foreground">{t("projects:joined", { date: new Date(member.joined_at).toLocaleDateString(uiLocale()) })}</span>
          {canModify(member) ? <div className="ml-auto flex items-center gap-2">
            <MemberRoleSelect label={t("projects:memberRoleFor", { name: name(member) })} value={member.role} roles={roles}
              disabled={busy || loading} onChange={role => change(() => updateProjectMember(project.id, member.id, { role }), "projects:memberUpdated")} />
            <Button size="icon" variant="ghost" className="cyber-btn-ghost size-10 text-destructive" disabled={busy || loading}
              aria-label={t("projects:removeMemberNamed", { name: name(member) })} title={t("projects:removeMember")} onClick={() => setRemoving(member)}>
              <UserMinus />
            </Button>
          </div> : <Badge className={member.role === "admin" ? "cyber-badge-info" : "cyber-badge-muted"}>{t(projectRoleLabels[member.role])}</Badge>}
        </li>
      ))}
    </ul>
    {loading && !members && <p role="status" className="p-4 text-sm text-muted-foreground">{t("common:loading")}</p>}
    {error && <div role="alert" className="flex items-center gap-3 p-4">
      {t("projects:membersLoadFailed")}<Button variant="outline" size="sm" onClick={refetch}>{t("common:retry")}</Button>
    </div>}
    {canManage && adding && <AddMemberDialog projectId={project.id} roles={roles} busy={busy}
      close={() => { if (!busy) setAdding(false); }}
      add={input => change(() => addProjectMember(project.id, input), "projects:memberAdded")} />}
    {removing && canModify(removing) && <AlertDialog open onOpenChange={() => { if (!busy) setRemoving(null); }}>
      <AlertDialogContent className="cyber-dialog motion-reduce:animate-none">
        <AlertDialogHeader>
          <AlertDialogTitle>{t("projects:removeMember")}</AlertDialogTitle>
          <AlertDialogDescription className="break-words">
            {t("projects:confirmRemoveMember", { name: name(removing), project: project.name })}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel disabled={busy} className="cyber-btn-outline">{t("common:cancel")}</AlertDialogCancel>
          <AlertDialogAction disabled={busy} onClick={e => {
            e.preventDefault();
            void change(() => removeProjectMember(project.id, removing.id), "projects:memberRemoved");
          }}>{t("projects:removeMember")}</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>}
  </section>;
}
