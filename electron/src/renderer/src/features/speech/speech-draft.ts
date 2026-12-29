import { Store } from '@tanstack/store';
import type { Archetype } from '@shared/api/archetypes-types';

/** The page's own script and voice, kept while you visit other pages this session. */
export const speechDraft = new Store<{ text: string; voice: Archetype | null }>({
  text: '',
  voice: null,
});
