import { CheckIcon, DownloadIcon, PlayIcon } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog';
import { WaveformPlayer } from '@/components/waveform-player';
import { apiJson, apiPath, describeError } from '@/lib/api/client';
import { saveExport } from '@/lib/export-history';

type ClipTakes = {
  revision: number;
  selected: string | null;
  selection_unavailable?: boolean;
  takes: string[];
  times: Record<string, number>;
};

export function DubClipTakes({
  job,
  language,
  cue,
  close,
}: {
  job: string;
  language: string;
  cue: string;
  close: () => void;
}) {
  const { t, i18n } = useTranslation();
  const client = useQueryClient();
  const queryKey = ['dub-clip-takes', job, language, cue];
  const path = '/dub/clip-takes/' + [job, language, cue].map(encodeURIComponent).join('/');
  const [playing, setPlaying] = useState<string>();
  // The last action's failure. Resetting a mutation would also forget that it is still running.
  const [failure, setFailure] = useState<unknown>();
  const list = useQuery({
    queryKey,
    queryFn: ({ signal }) => apiJson<ClipTakes>(path, { signal }),
    refetchOnMount: 'always',
  });
  const choose = useMutation({
    mutationFn: (take: string | null) =>
      apiJson<ClipTakes>(path, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ revision: list.data?.revision, take }),
      }),
    onMutate: () => setFailure(undefined),
    onSuccess: async (state) => {
      await client.cancelQueries({ queryKey, exact: true });
      client.setQueryData(queryKey, state);
    },
    onError: (reason) => {
      setFailure(reason);
      void list.refetch();
    },
  });
  const save = useMutation({
    // This dialog lists every recent take of ONE cue and language, so those two
    // do not name a file on their own: every take was offered the same name, so
    // accepting it twice replaces the take saved first, and in the browser the
    // downloads differ only by its own "(1)" suffix. The take is the server's
    // own identity for the recording, so it also ties a saved file to its row.
    mutationFn: (take: string) =>
      saveExport(apiPath(path + '/' + take), `${cue}_${language}_${take}.wav`),
    onMutate: () => setFailure(undefined),
    onError: setFailure,
  });
  const error = failure || list.error;
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) close();
      }}
    >
      <DialogContent>
        <DialogTitle>{t('dub.clip_takes')}</DialogTitle>
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {describeError(error)}
          </p>
        )}
        {list.isPending && <p role="status">{t('common.loading')}</p>}
        {list.data?.selection_unavailable && (
          <p role="alert" className="text-sm text-destructive">
            {t('dub.clip_unavailable')}
          </p>
        )}
        {list.data && (
          <div className="divide-y divide-border">
            {[null, ...list.data.takes].map((take) => {
              const active = !list.data.selection_unavailable && list.data.selected === take;
              const label = take
                ? new Date(list.data.times[take] * 1000).toLocaleString(i18n.language, {
                    dateStyle: 'short',
                    timeStyle: 'medium',
                  })
                : t('dub.clip_latest');
              return (
                <div key={take || 'latest'} className="flex items-center gap-2 py-1">
                  <Button
                    variant="ghost"
                    className="min-w-0 flex-1 justify-start"
                    aria-pressed={active}
                    disabled={choose.isPending}
                    onClick={() => choose.mutate(take)}
                  >
                    <CheckIcon aria-hidden="true" className={active ? '' : 'invisible'} />
                    {label}
                  </Button>
                  {take && (
                    <Button
                      variant="ghost"
                      size="icon-sm"
                      aria-label={t('common.play') + ' · ' + label}
                      onClick={() => setPlaying(take)}
                    >
                      <PlayIcon />
                    </Button>
                  )}
                  {take && (
                    <Button
                      variant="ghost"
                      size="icon-sm"
                      aria-label={t('clone.download') + ' · ' + label}
                      title={t('clone.download')}
                      disabled={save.isPending}
                      onClick={() => save.mutate(take)}
                    >
                      <DownloadIcon />
                    </Button>
                  )}
                </div>
              );
            })}
          </div>
        )}
        {playing && (
          <WaveformPlayer
            key={playing}
            src={apiPath(path + '/' + playing)}
            source="dub-clip-takes"
            autoPlay
            compact
          />
        )}
      </DialogContent>
    </Dialog>
  );
}
