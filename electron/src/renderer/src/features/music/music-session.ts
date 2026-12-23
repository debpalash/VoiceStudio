import type { Credits, Direction } from './music-profile';
import { createGenerationSession } from '../tools/generation-session';
import { presets } from './music-presets';
export type Take = {
  wav_only?: boolean;
  id: string;
  audio_url: string;
  seed: number;
  duration_s: number;
};

const initial = {
  prompt: presets[0].prompt,
  custom: '',
  direction: {} as Direction,
  credits: {} as Credits,
  parent: null as string | null,
  operation: 'new' as 'new' | 'extend' | 'remix',
  sourceTrack: null as { id: string; title: string; duration: number } | null,
  lyrics: '',
  duration: 30,
  seed: '',
  score: false,
  takePrompt: '',
  take: undefined as Take | undefined,
};
export const musicSession = createGenerationSession({
  ...initial,
  previous: undefined as typeof initial | undefined,
});
