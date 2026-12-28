import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { PlusIcon, Trash2Icon } from 'lucide-react';
import { apiJson } from '@/lib/api/client';
import { LoadFailed } from '@/components/load-failed';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { SettingsSection } from './settings-layout';

const ENDPOINT = '/api/settings/word-replacements';
const QUERY_KEY = ['word-replacements'];
const MAX_CHARS = 200;
const MAX_ENTRIES = 500;

export interface WordReplacement {
  from: string;
  to: string;
}

interface Saved {
  entries: WordReplacement[];
}

const same = (a: WordReplacement[], b: WordReplacement[]) =>
  a.length === b.length && a.every((row, i) => row.from === b[i].from && row.to === b[i].to);

/** An unsaved edit, and the saved list it was made from. */
interface Draft {
  base: WordReplacement[];
  rows: WordReplacement[];
}

/** Phrases the server takes for the same one: it ignores case and extra spaces. */
const phrase = (row: WordReplacement) =>
  row.from.trim().replace(/\s+/g, ' ').replace(/[İı]/g, 'i').toLowerCase();

/**
 * The edit with the entries that were saved elsewhere since it began. Saving
 * replaces the whole list, so without them it would delete those entries.
 */
function withNewEntries({ base, rows }: Draft, saved: WordReplacement[]): WordReplacement[] {
  const known = new Set([...base, ...rows].map(phrase));
  return [...rows, ...saved.filter((row) => !known.has(phrase(row)))];
}

/**
 * Find-and-replace list for transcripts (#4751): fixes names and terms every
 * recognizer gets wrong, for dictation, Transcribe and reference transcripts.
 */
export function WordReplacementsSettings() {
  const { t } = useTranslation();
  const client = useQueryClient();
  const query = useQuery({
    queryKey: QUERY_KEY,
    queryFn: ({ signal }) => apiJson<Saved>(ENDPOINT, { signal }),
  });
  // null while the rows mirror the saved list; set only for an unsaved edit.
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const saved = query.data?.entries ?? [];
  const rows = draft ? withNewEntries(draft, saved) : saved;
  const edit = (next: WordReplacement[]) =>
    setDraft(same(next, saved) ? null : { base: saved, rows: next });
  const save = async () => {
    if (busy || !draft) return;
    setBusy(true);
    setError(false);
    try {
      const result = await apiJson<Saved>(ENDPOINT, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ entries: rows.filter((row) => row.from.trim()) }),
      });
      client.setQueryData(QUERY_KEY, result);
      setDraft(null);
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  };

  if (query.isError && !query.data)
    return (
      <SettingsSection collapsible title={t('dictation.replacements_title')}>
        <p role="alert" className="p-4 text-sm text-destructive">
          {t('common.error')}
        </p>
        <div className="px-4 pb-4">
          <Button variant="outline" onClick={() => void query.refetch()}>
            {t('backend.retry')}
          </Button>
        </div>
      </SettingsSection>
    );
  if (!query.data) return null;
  return (
    <SettingsSection collapsible title={t('dictation.replacements_title')}>
      <div className="space-y-3 px-3.5 py-2.5">
        <p className="text-sm text-muted-foreground">{t('dictation.replacements_desc')}</p>
        {query.isError && <LoadFailed retry={() => void query.refetch()} />}
        {rows.length > 0 && (
          <ul className="space-y-2">
            {rows.map((row, index) => (
              <li key={index} className="flex flex-wrap items-center gap-2">
                <Input
                  aria-label={t('dictation.replacements_from')}
                  placeholder={t('dictation.replacements_from')}
                  maxLength={MAX_CHARS}
                  className="w-full @2xl:w-56"
                  value={row.from}
                  disabled={busy}
                  onChange={(event) =>
                    edit(rows.map((r, i) => (i === index ? { ...r, from: event.target.value } : r)))
                  }
                />
                <span aria-hidden="true" className="text-muted-foreground">
                  →
                </span>
                <Input
                  aria-label={t('dictation.replacements_to')}
                  placeholder={t('dictation.replacements_to')}
                  maxLength={MAX_CHARS}
                  className="w-full @2xl:w-56"
                  value={row.to}
                  disabled={busy}
                  onChange={(event) =>
                    edit(rows.map((r, i) => (i === index ? { ...r, to: event.target.value } : r)))
                  }
                />
                <Button
                  size="icon"
                  variant="ghost"
                  aria-label={t('dictation.replacements_remove')}
                  disabled={busy}
                  onClick={() => edit(rows.filter((_, i) => i !== index))}
                >
                  <Trash2Icon aria-hidden="true" className="size-4" />
                </Button>
              </li>
            ))}
          </ul>
        )}
        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            variant="outline"
            disabled={busy || rows.length >= MAX_ENTRIES}
            onClick={() => edit([...rows, { from: '', to: '' }])}
          >
            <PlusIcon aria-hidden="true" className="size-4" />
            {t('dictation.replacements_add')}
          </Button>
          {/* Saving replaces the whole list, so not from one that may be out of date. */}
          <Button size="sm" disabled={busy || !draft || query.isError} onClick={() => void save()}>
            {t('common.save')}
          </Button>
          {error && (
            <span role="alert" className="text-xs text-destructive">
              {t('common.error')}
            </span>
          )}
        </div>
      </div>
    </SettingsSection>
  );
}
