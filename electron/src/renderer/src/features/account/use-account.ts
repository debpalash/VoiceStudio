import { useEffect, useState } from 'react';
import { getBridge } from '@/components/bridge';
import type { AccountPublicState } from '../../../../preload/index.d';

export function useAccount() {
  const account = getBridge()?.account;
  const [state, setState] = useState<AccountPublicState | undefined>();
  const [readFailed, setReadFailed] = useState(false);
  useEffect(() => {
    if (!account) return;
    let live = true;
    void account
      .get()
      .then((s) => live && setState(s))
      .catch(() => live && setReadFailed(true));
    const off = account.onState((s) => live && setState(s));
    return () => {
      live = false;
      off();
    };
  }, [account]);
  return {
    supported: Boolean(account),
    state,
    loading: Boolean(account && !state && !readFailed),
    setSwitches: async (p: { accountEnabled?: boolean; syncEnabled?: boolean }) => {
      if (!account) return;
      try {
        const next = await account.setSwitches(p);
        setState(next);
        return next;
      } catch {
        // Main applies the change for this run even when saving fails; show what is real.
        const next = await account.get().catch(() => undefined);
        if (next) setState(next);
        return next;
      }
    },
    /** Reload profile, plan and photo from VoiceStudio Cloud (Refresh, or Retry after a failure). */
    refresh: async () => {
      if (!account) return;
      const next = await account.refresh().catch(() => undefined);
      if (next) setState(next);
    },
    /** Saves a new display name to VoiceStudio Cloud; throws when the server refuses it. */
    updateProfile: async (patch: { display_name: string }) => {
      if (!account) return;
      setState(await account.updateProfile(patch));
    },
    signIn: () => account?.signIn(),
    cancelSignIn: () => account?.cancelSignIn(),
    signOut: () => account?.signOut(),
  };
}
