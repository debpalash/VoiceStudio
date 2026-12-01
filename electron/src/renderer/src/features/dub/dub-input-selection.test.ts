import { expect, it } from 'vitest';
import { clearDubInputFiles, dubInputSelection, setDubInputSelection, submitDubInput } from './dub-input-selection';

it('keeps a profile chosen while a handoff was pending', async () => {
  clearDubInputFiles();
  const media = new File(['x'], 'a.mp4');
  setDubInputSelection({ media, profileId: 'a' });
  await submitDubInput(
    async () => {
      setDubInputSelection({ profileId: 'b' });
      return true;
    },
    async () => false,
  );
  expect(dubInputSelection.state.profileId).toBe('b');
  expect(dubInputSelection.state.media).toBe(media);
  clearDubInputFiles();
});
