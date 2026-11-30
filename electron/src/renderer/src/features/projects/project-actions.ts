import type { QueryClient, UseQueryResult } from '@tanstack/react-query';
import type { useNavigate } from '@tanstack/react-router';
import type { TFunction } from 'i18next';
import type { Dispatch, RefObject, SetStateAction } from 'react';
import { getBridge } from '@/components/bridge';
import { apiJson, describeError } from '@/lib/api/client';
import { deleteHistoryItem, fullTake } from '@/lib/api/history';
import type { HistoryItem, Profile } from '@/lib/api/types';
import { patchCloneSettings } from '@/lib/store/clone-settings';
import { selectCloneProfile } from '@/lib/store/reference';
import { useDeleteProfile } from '@/hooks/use-profiles';
import { removeTranscription, type TranscriptEntry } from '@shared/utils/transcriptionsStore';
import {
  blankLongformDraft,
  editLongform,
  replaceLongformDraft,
  longformSession,
  type Mode,
  type useLongformSession,
} from '../longform/longform-session';
import { projectLibrary } from '../longform/project-library';
import {
  dubSession,
  openDubProject,
  attachDubProject,
  detachDubProject,
  type useDubSession,
} from '../dub/dub-session';
import { dubInputSelection } from '../dub/dub-input-selection';
import type { DubProject } from './project-format';
import type { LibraryKind } from './library-filter';
import type { RenderRecord } from './render-details';

export interface ExportRecord {
  id: string;
  filename: string;
  destination_path: string;
  mode?: string;
  created_at?: number | string;
}

export interface LibraryRow {
  key: string;
  id: string;
  kind: LibraryKind;
  name: string;
  subtitle: string;
  updatedAt: number;
  projectKind?: 'dub' | Mode;
  profile?: Profile;
  transcript?: TranscriptEntry;
  take?: HistoryItem;
  export?: ExportRecord;
  render?: RenderRecord;
}

export interface ProjectActionsInput {
  session: ReturnType<typeof useDubSession>;
  longform: ReturnType<typeof useLongformSession>;
  client: QueryClient;
  navigate: ReturnType<typeof useNavigate>;
  t: TFunction;
  confirm: { id: string; kind: 'dub' | Mode; action: 'open' | 'rename' } | null;
  rename: string;
  deleting: LibraryRow[] | null;
  busy: boolean;
  setBusy: Dispatch<SetStateAction<boolean>>;
  setError: Dispatch<SetStateAction<string | null>>;
  setConfirm: Dispatch<SetStateAction<ProjectActionsInput['confirm']>>;
  setDeleting: Dispatch<SetStateAction<LibraryRow[] | null>>;
  setDeleteError: Dispatch<SetStateAction<string | null>>;
  setDeletedCount: Dispatch<SetStateAction<number>>;
  setSelected: Dispatch<SetStateAction<Set<string>>>;
  pending: RefObject<boolean>;
  projectLoad: RefObject<AbortController | null>;
  deleteProfile: ReturnType<typeof useDeleteProfile>;
  profiles: UseQueryResult<Profile[]>;
}

export function useProjectActions({
  session,
  longform,
  client,
  navigate,
  t,
  confirm,
  rename,
  deleting,
  busy,
  setBusy,
  setError,
  setConfirm,
  setDeleting,
  setDeleteError,
  setDeletedCount,
  setSelected,
  pending,
  projectLoad,
  deleteProfile,
  profiles,
}: ProjectActionsInput) {
  const locked =
    busy ||
    !!longform.active ||
    !!session.recovery ||
    !['idle', 'editing', 'done'].includes(session.phase);
  const act = async (work: () => Promise<void>) => {
    if (pending.current || locked) return;
    pending.current = true;
    setBusy(true);
    setError(null);
    try {
      await work();
      await Promise.all([
        client.invalidateQueries({ queryKey: ['projects'] }),
        client.invalidateQueries({ queryKey: ['longform-projects'] }),
      ]);
    } catch (error) {
      setError(describeError(error));
    } finally {
      pending.current = false;
      setBusy(false);
    }
  };
  const apply = () =>
    act(async () => {
      if (!confirm) return;
      if (confirm.kind !== 'dub') {
        if (longformSession.state.active) throw new Error(t('projects.longform_active'));
        if (confirm.action === 'rename') await projectLibrary.rename(confirm.id, rename);
        else {
          const project = (await projectLibrary.list()).find(
            (project) => project.id === confirm.id,
          );
          if (longformSession.state.active) throw new Error(t('projects.longform_active'));
          if (!project) throw new Error(t('projects.project_unavailable'));
          replaceLongformDraft(project.mode, {
            ...blankLongformDraft(),
            ...structuredClone(project.draft),
            projectId: project.id,
          });
          await navigate({
            to: project.mode === 'stories' ? '/stories' : '/audiobook',
          });
        }
      } else {
        const path = '/projects/' + encodeURIComponent(confirm.id);
        if (confirm.action === 'rename') {
          await apiJson(path, {
            method: 'PATCH',
            body: JSON.stringify({ name: rename.trim() }),
          });
          if (session.project?.id === confirm.id) {
            attachDubProject(session, {
              ...session.project,
              name: rename.trim(),
            });
          }
        } else {
          const snapshot = dubSession.state;
          const selectedInputs = dubInputSelection.state;
          const controller = new AbortController();
          projectLoad.current = controller;
          let project: DubProject;
          try {
            project = await apiJson<DubProject>(path, {
              signal: controller.signal,
            });
          } catch (error) {
            if (controller.signal.aborted) return;
            throw error;
          } finally {
            projectLoad.current = null;
          }
          if (controller.signal.aborted) return;
          if (dubSession.state !== snapshot || dubInputSelection.state !== selectedInputs) {
            throw new Error(t('projects.draft_changed'));
          }
          if (longformSession.state.active) throw new Error(t('audiobook.blocked.busy'));
          if (!openDubProject(project)) throw new Error(t('sidebarTools.wait'));
          await navigate({ to: '/dub' });
        }
      }
      setConfirm(null);
    });

  const requestDelete = (targets: LibraryRow[]) => {
    if (locked || !targets.length) return;
    setConfirm(null);
    setDeleteError(null);
    setDeleting(targets);
  };
  const deleteRows = async () => {
    if (pending.current || locked || !deleting?.length) return;
    pending.current = true;
    setBusy(true);
    setDeleteError(null);
    const failed: LibraryRow[] = [];
    const removed = new Set<string>();
    const messages: string[] = [];
    try {
      for (const row of deleting) {
        try {
          const id = encodeURIComponent(row.id);
          if (row.projectKind === 'dub') {
            await apiJson('/projects/' + id, { method: 'DELETE' });
            detachDubProject(row.id);
          } else if (row.projectKind) {
            await projectLibrary.remove(row.id);
            for (const mode of ['stories', 'audiobook'] as const) {
              if (longformSession.state.drafts[mode].projectId === row.id)
                editLongform(mode, { projectId: null });
            }
          } else if (row.profile) await deleteProfile.mutateAsync(row.id);
          else if (row.take) await deleteHistoryItem(row.id);
          else if (row.transcript) removeTranscription(row.transcript.id);
          else if (row.export) await apiJson('/export/history/' + id, { method: 'DELETE' });
          else if (row.render) await apiJson('/longform/jobs/' + id, { method: 'DELETE' });
          removed.add(row.key);
        } catch (error) {
          failed.push(row);
          messages.push(row.name + ': ' + describeError(error));
        }
      }
      setSelected((current) => new Set([...current].filter((key) => !removed.has(key))));
      setDeletedCount(removed.size);
      setDeleting(failed.length ? failed : null);
      setDeleteError(messages.length ? messages.join('\n') : null);
      await Promise.all(
        [
          'projects',
          'longform-projects',
          'profiles',
          'history',
          'export-history',
          'longform-jobs',
        ].map((key) => client.invalidateQueries({ queryKey: [key] })),
      );
    } finally {
      pending.current = false;
      setBusy(false);
    }
  };

  const useProfile = async (profile: Profile) => {
    selectCloneProfile(profile);
    await navigate({ to: '/clone' });
  };
  const reuseTake = async (listed: HistoryItem) => {
    const take = await fullTake(listed);
    patchCloneSettings({
      text: take.text,
      language: take.language || 'Auto',
      selectedProfileId: take.profile_id,
      // Never carry the previous voice's transcript onto the reused take's voice.
      refText: profiles.data?.find((profile) => profile.id === take.profile_id)?.ref_text ?? '',
      instruct: take.instruct || '',
    });
    await navigate({ to: '/clone' });
  };
  const reveal = async (record: ExportRecord) => {
    const bridge = getBridge();
    if (bridge) await bridge.files.revealPath(record.destination_path);
    else
      await apiJson('/export/reveal', {
        method: 'POST',
        body: JSON.stringify({ path: record.destination_path }),
      });
  };

  return {
    locked,
    apply,
    requestDelete,
    deleteRows,
    useProfile,
    reuseTake,
    reveal,
  };
}
