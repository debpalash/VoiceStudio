import { Store } from '@tanstack/store';

/**
 * Whether the dubbing page asks about a new project. Kept outside the page, which
 * is rebuilt when its project was deleted elsewhere. "Start creating > Dubbing"
 * asks from the library (#5029); the page drops a question that does not apply.
 */
export const dubNewProjectOpen = new Store(false);

export const setDubNewProjectOpen = (open: boolean) => dubNewProjectOpen.setState(() => open);
