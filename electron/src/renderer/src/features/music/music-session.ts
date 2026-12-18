import { createGenerationSession } from '../tools/generation-session';
import { presets } from './music-presets';
export type Take = { id: string; audio_url: string; seed: number; duration_s: number };

export const musicSession = createGenerationSession({
  prompt: presets[0].prompt,
  custom: '',
  lyrics: '',
  duration: 30,
  seed: '',
  score: false,
  takePrompt: '',
  take: undefined as Take | undefined,
});
