import { useEffect } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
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
  const queryClient = useQueryClient();
  const reachable = isBackendReachable(backend.stage);
  const activity = useQuery({
    queryKey: [...API_ACTIVITY_QUERY_KEY, backend.baseUrl],
    queryFn: ({ signal }) => apiJson<ApiActivitySnapshot>('/system/api-activity', { signal }),
    enabled: reachable && !paused,
    staleTime: 0,
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: !paused,
    refetchInterval: (query) =>
      paused || isActivityForbidden(query.state.error) ? false : API_ACTIVITY_POLL_MS,
    refetchIntervalInBackground: false,
  });
  useEffect(() => {
    if (paused) {
      void queryClient.cancelQueries({
        queryKey: [...API_ACTIVITY_QUERY_KEY, backend.baseUrl],
        exact: true,
      });
    }
  }, [paused, queryClient, backend.baseUrl]);
  const clear = useMutation({
    mutationFn: () => apiJson('/system/api-activity', { method: 'DELETE' }),
    onSuccess: () => activity.refetch(),
  });
  return { activity, clear, reachable };
}
