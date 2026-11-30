import { useMutation, useQuery } from '@tanstack/react-query';
import { ApiError, apiJson } from '@/lib/api/client';
import { isBackendReachable, useBackendStatus } from '@/hooks/use-backend-status';
import type { ApiActivitySnapshot } from './types';

export const API_ACTIVITY_QUERY_KEY = ['api-activity'] as const;
export const API_ACTIVITY_POLL_MS = 2_000;

export function isActivityForbidden(error: unknown): boolean {
  return error instanceof ApiError && error.status === 403;
}

export function useApiActivity(paused: boolean) {
  const backend = useBackendStatus();
  const reachable = isBackendReachable(backend.stage);
  const activity = useQuery({
    queryKey: [...API_ACTIVITY_QUERY_KEY, backend.baseUrl],
    queryFn: ({ signal }) => apiJson<ApiActivitySnapshot>('/system/api-activity', { signal }),
    enabled: reachable,
    staleTime: 0,
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: !paused,
    refetchInterval: (query) =>
      paused || isActivityForbidden(query.state.error) ? false : API_ACTIVITY_POLL_MS,
    refetchIntervalInBackground: false,
  });
  const clear = useMutation({
    mutationFn: () => apiJson('/system/api-activity', { method: 'DELETE' }),
    onSuccess: () => activity.refetch(),
  });
  return { activity, clear, reachable };
}
