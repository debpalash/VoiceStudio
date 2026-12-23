import { useQuery } from '@tanstack/react-query';
import { apiJson } from '@/lib/api/client';

/**
 * Whether the selected speech-to-text engine has no model to run.
 *
 * The engine list only says that its software is installed. False while the
 * answer is unknown (still loading, or a computer that will not say).
 */
export function useAsrModelMissing(
  activeEngine: string | null | undefined,
  activeModel: string | null | undefined,
  models: { repo_id: string; role: string; installed: boolean }[] | undefined,
  enabled: boolean,
) {
  const installed = models
    ?.filter((model) => model.installed && model.role.toLowerCase() === 'asr')
    .map((model) => model.repo_id)
    .sort();
  const readiness = useQuery({
    // Asked again whenever the engine, its chosen model or the installed models change.
    queryKey: ['transcription-readiness', 'accurate', activeEngine, activeModel, installed],
    queryFn: ({ signal }) =>
      apiJson<{ ready: boolean }>('/dictation/readiness?purpose=transcribe', { signal }),
    enabled: enabled && Boolean(activeEngine && models),
    retry: false,
    staleTime: 30_000,
  });
  return readiness.data?.ready === false;
}
