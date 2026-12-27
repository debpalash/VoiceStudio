import { Store } from '@tanstack/store';
import { apiJson } from '@/lib/api/client';

export const translationInstall = new Store<{ id: string; title: string } | null>(null);
export const batchPackInstall = new Store('');
export const argosInstall = new Store('');
export const installingEngines = new Store<Record<string, string>>({});
export function trackEngine(id: string, name?: string) {
  const title = name || id;
  if (installingEngines.state[id] !== title)
    installingEngines.setState((current) => ({ ...current, [id]: title }));
}
export const audioRuntimeId = 'runtime:audio.cpp';
export const engineInstallQuery = (id: string) => ({
  queryKey: id === audioRuntimeId ? ['audiocpp-runtime-install'] : ['engine-install', id],
  queryFn: () =>
    apiJson<{
      installed: boolean;
      supported?: boolean;
      repair_available?: boolean;
      /** The app installed it, so the app may delete it (never a user's own clone). */
      managed?: boolean;
      install_allowed?: boolean;
      job: null | {
        state: string;
        /** The user cancelled it and it has not stopped yet. */
        cancelling?: boolean;
        disk_space?: { required: number; free: number };
        weights_progress?: { filename: string; downloaded: number; total: number } | null;
        progress?: number;
        steps?: { name?: string; state: string }[];
        error?: string | null;
        remediation?: string | null;
      };
    }>(
      id === audioRuntimeId
        ? '/engines/audiocpp/runtime/install/status'
        : `/engines/sidecar/${encodeURIComponent(id)}/install/status`,
    ),
});
