import { useEffect, useState } from 'react';
import { getBridge } from '@/components/bridge';
import type { AccountPublicState } from '../../../../preload/index.d';

export function useAccount() {
  const account = getBridge()?.account;
  const [state, setState] = useState<AccountPublicState | undefined>();
  const [readFailed, setReadFailed] = useState(false);
  const [readAttempt, setReadAttempt] = useState(0);
  useEffect(() => {
    if (!account) return;
    let live = true;
    let receivedUpdate = false;
    void account
      .get()
      .then((s) => live && !receivedUpdate && setState(s))
      .catch(() => live && !receivedUpdate && setReadFailed(true));
    const off = account.onState((s) => {
      if (!live) return;
      receivedUpdate = true;
      setReadFailed(false);
      setState(s);
    });
    return () => {
      live = false;
      off();
    };
  }, [account, readAttempt]);
  return {
    supported: Boolean(account),
    readFailed,
    retryRead: () => {
      setReadFailed(false);
      setReadAttempt((attempt) => attempt + 1);
    },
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
        // The recovered live state cannot confirm that the choice was saved.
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
