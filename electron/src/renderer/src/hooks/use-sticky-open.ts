import { useState } from 'react';

/** A disclosure that stays the way the user left it, across runs and restarts. */
export function useStickyOpen(key: string, initial = false) {
  const [open, setOpen] = useState(() => {
    try {
      const stored = localStorage.getItem(key);
      return stored === null ? initial : stored === '1';
    } catch {
      return initial;
    }
  });
  const toggle = () => {
    setOpen(!open);
    try {
      localStorage.setItem(key, open ? '0' : '1');
    } catch {
      // The choice still holds for this session.
    }
  };
  return [open, toggle] as const;
}
