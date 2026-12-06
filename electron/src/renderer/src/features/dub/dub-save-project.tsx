import { useId, useLayoutEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Store, useStore } from '@tanstack/react-store';
import { useTranslation } from 'react-i18next';
import { CopyPlusIcon, SaveIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { apiJson, describeError } from '@/lib/api/client';
import { cn } from '@/lib/utils';
import { longformSession, useLongformSession } from '../longform/longform-session';
import { projectPayload } from '../projects/project-format';
import { attachDubProject, dubSession, useDubSession } from './dub-session';

// Save and Save and start new can be mounted together for the same draft.
const projectSavePending = new Store(false);

/**
 * Save the open dub as a project, beside the dub's saved projects. It lives in
 * Dubbing (not the Projects library) because it saves the work on this page.
 */
export function DubSaveProject({
  onSaved,
  onSavingChange,
}: {
  onSaved?: () => void;
  onSavingChange?: (saving: boolean) => void;
} = {}) {
  const inputId = useId();
  const { t } = useTranslation();
  const client = useQueryClient();
  const session = useDubSession();
  const longform = useLongformSession();
  const current = session.project?.name || session.filename;
  // Follows the project's name (a rename from Projects) until the user types their own.
  const [draft, setDraft] = useState<{ base: string; value: string } | null>(null);
  const name = draft && draft.base === current ? draft.value : current;
  const busy = useStore(projectSavePending);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<'project' | 'snapshot' | null>(null);
  const mounted = useRef(false);
  useLayoutEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  if (!session.jobId) return null;
  const locked =
    busy ||
    !!longform.active ||
    !!session.recovery ||
    !['idle', 'editing', 'done'].includes(session.phase);
  const save = async (copy: boolean) => {
    if (projectSavePending.state || locked || !name.trim()) return;
    projectSavePending.setState(() => true);
    onSavingChange?.(true);
    setError(null);
    setSaved(null);
    try {
      const snapshot = session;
      const payload = projectPayload(snapshot, name);
      const id = copy ? undefined : snapshot.project?.id;
      const result = await apiJson<{ id: string }>(
        '/projects' + (id ? '/' + encodeURIComponent(id) : ''),
        { method: id ? 'PUT' : 'POST', body: JSON.stringify(payload) },
      );
      const unchanged = dubSession.state === snapshot;
      attachDubProject(snapshot, { ...payload, id: result.id });
      if (mounted.current) {
        setDraft(null);
        setSaved(unchanged ? 'project' : 'snapshot');
        // The caller's start-new closure predates this await; a longform render may
        // have started meanwhile, so read the live lock.
        if (unchanged && !longformSession.state.active) onSaved?.();
      }
      await client.invalidateQueries({ queryKey: ['projects'] });
    } catch (failure) {
      if (mounted.current) setError(describeError(failure));
    } finally {
      projectSavePending.setState(() => false);
      onSavingChange?.(false);
    }
  };
  // In the switcher the field is the project's name with Save beside it; the
  // start-new dialog keeps a visible label because nothing else names the field.
  const inline = !onSaved;
  return (
    <form
      data-slot="dub-save-project"
      className={cn('shrink-0 space-y-2', inline ? 'p-2' : 'border-b border-border/45 p-2.5')}
      onSubmit={(event) => {
        event.preventDefault();
        void save(false);
      }}
    >
      <label htmlFor={inputId} className={inline ? 'sr-only' : 'text-xs font-medium'}>
        {t('sidebar.save_project')}
      </label>
      <div className="flex items-center gap-1">
        <Input
          id={inputId}
          value={name}
          onChange={(event) => setDraft({ base: current, value: event.target.value })}
          disabled={locked}
          className="h-8 min-w-0 flex-1 text-[13px] font-medium"
        />
        <Button type="submit" size="sm" disabled={locked || !name.trim()}>
          <SaveIcon />
          {t(onSaved ? 'projectActions.save_new' : 'common.save')}
        </Button>
        {session.project && inline && (
          <Button
            type="button"
            size="icon-sm"
            variant="ghost"
            aria-label={t('sidebar.save_new_project')}
            title={t('sidebar.save_new_project')}
            disabled={locked || !name.trim()}
            onClick={() => void save(true)}
          >
            <CopyPlusIcon />
          </Button>
        )}
      </div>
      {saved && (
        <p role="status" className="px-0.5 text-xs text-muted-foreground">
          {t(saved === 'snapshot' ? 'projectActions.saved_snapshot' : 'app.toast_project_saved')}
        </p>
      )}
      {error && (
        <p role="alert" className="px-0.5 text-xs text-destructive">
          {error}
        </p>
      )}
    </form>
  );
}
