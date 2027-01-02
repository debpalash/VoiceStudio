import { useCallback, useEffect, useState } from 'react';
import { FAVORITES_KEY, readFavorites } from '@/features/gallery/favorites';
import { onStorageKey } from '@/lib/storage-events';

/** The Voice Gallery's stars, shared with the Gallery page. */
export function useFavoriteVoices() {
  const [favorites, setFavorites] = useState(readFavorites);
  useEffect(() => onStorageKey(FAVORITES_KEY, () => setFavorites(readFavorites())), []);
  const toggle = useCallback((id: string) => {
    setFavorites((current) => {
      const next = current.includes(id)
        ? current.filter((value) => value !== id)
        : [...current, id];
      try {
        localStorage.setItem(FAVORITES_KEY, JSON.stringify(next));
      } catch {
        /* Keep the star for this visit. */
      }
      return next;
    });
  }, []);
  return { favorites, toggle };
}
