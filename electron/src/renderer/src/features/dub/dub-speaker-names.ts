import { Store } from '@tanstack/store';
import { useStore } from '@tanstack/react-store';

const KEY = 'voicestudio.dub.speakerNames.v1';
const MAX_PROJECTS = 40;

type Names = Record<string, Record<string, string>>;

function read(): Names {
  try {
    const stored: unknown = JSON.parse(localStorage.getItem(KEY) || '{}');
    return stored && typeof stored === 'object' ? (stored as Names) : {};
  } catch {
    return {};
  }
}

/**
 * Names the user gives detected speakers ("Speaker 1" → "Host"). Display only:
 * the detected id stays what casting and the saved voice clone are keyed by.
 * Kept on this device, per project.
 */
export const dubSpeakerNames = new Store<Names>(read());

export const speakerLabel = (names: Names, jobId: string | null | undefined, speaker: string) =>
  (jobId && names[jobId]?.[speaker]) || speaker;

/** The display name for one speaker; re-renders only when that name changes. */
export const useSpeakerLabel = (jobId: string | null | undefined, speaker: string) =>
  useStore(dubSpeakerNames, (names) => speakerLabel(names, jobId, speaker));

export function renameDubSpeaker(jobId: string | null | undefined, speaker: string, name: string) {
  if (!jobId || !speaker) return;
  dubSpeakerNames.setState((names) => {
    const { [jobId]: current = {}, ...others } = names;
    const { [speaker]: _old, ...kept } = current;
    const label = name.trim();
    const project = label && label !== speaker ? { ...kept, [speaker]: label } : kept;
    const recent = Object.entries(others).slice(-(MAX_PROJECTS - 1));
    const next = Object.fromEntries(
      Object.keys(project).length ? [...recent, [jobId, project]] : recent,
    );
    try {
      localStorage.setItem(KEY, JSON.stringify(next));
    } catch {
      // The name still applies for this session.
    }
    return next;
  });
}
