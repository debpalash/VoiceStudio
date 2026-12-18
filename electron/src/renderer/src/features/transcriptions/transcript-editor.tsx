import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Columns2Icon, CopyIcon, ReplaceAllIcon, RotateCcwIcon } from 'lucide-react';
import { toast } from 'sonner';
import { preferredTranscript } from '@shared/utils/transcriptionFormat';
import { saveTranscriptEdit, type TranscriptEntry } from '@shared/utils/transcriptionsStore';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';

export function TranscriptEditor({
  entry,
  close,
  copy,
}: {
  entry: TranscriptEntry;
  close: () => void;
  copy: (text: string) => Promise<void>;
}) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState(() => preferredTranscript(entry));
  const [searching, setSearching] = useState(false);
  const [find, setFind] = useState('');
  const [replace, setReplace] = useState('');
  const [compare, setCompare] = useState(false);
  const baseline = entry.refined_text?.trim() || entry.text;
  const matches = find ? draft.split(find).length - 1 : 0;
  const save = () => {
    if (!draft.trim()) return;
    try {
      saveTranscriptEdit(entry, draft);
      close();
    } catch {
      toast.error(t('settings.llmp_save_failed'));
    }
  };
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) close();
      }}
    >
      <DialogContent className="studio-scrollbar max-h-[90dvh] overflow-y-auto sm:max-w-3xl">
        <div className="flex flex-wrap items-center gap-2 pe-10">
          <DialogTitle className="me-auto">{t('clone.edit')}</DialogTitle>
          <Button
            variant={compare ? 'secondary' : 'ghost'}
            size="sm"
            aria-pressed={compare}
            onClick={() => setCompare(!compare)}
          >
            <Columns2Icon /> {t('compare.compare_btn')}
          </Button>
          <Button
            variant={searching ? 'secondary' : 'ghost'}
            aria-expanded={searching}
            size="sm"
            onClick={() => setSearching((v) => !v)}
          >
            <ReplaceAllIcon />
            {t('segment.search_placeholder')}
          </Button>
        </div>
        {searching && (
          <div className="flex flex-wrap items-center gap-2 rounded-xl bg-muted/40 p-2">
            <Input
              autoFocus
              className="min-w-32 flex-1"
              placeholder={t('segment.search_placeholder')}
              aria-label={t('segment.search_placeholder')}
              value={find}
              onChange={(e) => setFind(e.target.value)}
            />
            <Input
              className="min-w-32 flex-1"
              placeholder={t('segment.replace_placeholder')}
              aria-label={t('segment.replace_placeholder')}
              value={replace}
              onChange={(e) => setReplace(e.target.value)}
            />
            <Button
              variant="secondary"
              disabled={!matches || find === replace}
              onClick={() => setDraft(draft.replaceAll(find, () => replace))}
            >
              <ReplaceAllIcon /> {t('segment.replace_all')}
              {find && (
                <span className="tabular-nums" aria-live="polite">
                  {matches}
                </span>
              )}
            </Button>
          </div>
        )}
        <div className={compare ? 'grid gap-3 sm:grid-cols-2' : ''}>
          {compare && (
            <section aria-label={t('transcriptions.original_transcript')} className="min-w-0">
              <p className="mb-2 text-xs text-muted-foreground">
                {t('transcriptions.original_transcript')}
              </p>
              <p
                dir="auto"
                className="studio-scrollbar max-h-[20dvh] overflow-auto rounded-lg bg-muted/50 sm:h-[42dvh] sm:max-h-none p-4 text-base leading-7 whitespace-pre-wrap [overflow-wrap:anywhere]"
              >
                {entry.text}
              </p>
            </section>
          )}
          <label className="block min-w-0">
            {compare && (
              <span className="mb-2 block text-xs text-muted-foreground">{t('clone.edit')}</span>
            )}
            <Textarea
              autoFocus
              aria-label={t('clone.edit')}
              dir="auto"
              value={draft}
              className="studio-scrollbar h-[36dvh] overflow-auto p-4 text-base leading-7 [field-sizing:fixed] [overflow-wrap:anywhere] sm:h-[42dvh]"
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if ((e.metaKey || e.ctrlKey) && e.key === 'Enter' && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  save();
                }
              }}
            />
          </label>
        </div>
        <div className="sticky -bottom-1 flex flex-wrap items-center gap-2 bg-background py-1">
          <Button
            variant="ghost"
            className="me-auto"
            disabled={draft === baseline}
            onClick={() => setDraft(baseline)}
          >
            <RotateCcwIcon /> {t('stories.reset')}
          </Button>
          <Button variant="ghost" disabled={!draft.trim()} onClick={() => void copy(draft)}>
            <CopyIcon /> {t('transcriptions.copy')}
          </Button>
          <Button variant="ghost" onClick={close}>
            {t('common.cancel')}
          </Button>
          <Button disabled={!draft.trim()} onClick={save}>
            {t('common.save')}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
