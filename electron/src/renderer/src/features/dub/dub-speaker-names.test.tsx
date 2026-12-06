import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { dubSpeakerNames, renameDubSpeaker, speakerLabel } from './dub-speaker-names';
import { TimingWave } from './timing-wave';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

beforeEach(() => {
  localStorage.clear();
  dubSpeakerNames.setState(() => ({}));
});
afterEach(cleanup);

it('names a speaker per project without changing its id, and forgets an empty name', () => {
  renameDubSpeaker('job', 'Speaker 1', ' Host ');
  expect(speakerLabel(dubSpeakerNames.state, 'job', 'Speaker 1')).toBe('Host');
  expect(speakerLabel(dubSpeakerNames.state, 'other', 'Speaker 1')).toBe('Speaker 1');
  expect(localStorage.getItem('voicestudio.dub.speakerNames.v1')).toContain('Host');
  renameDubSpeaker('job', 'Speaker 1', '');
  expect(speakerLabel(dubSpeakerNames.state, 'job', 'Speaker 1')).toBe('Speaker 1');
  expect(dubSpeakerNames.state).toEqual({});
});

it('renames from the cast row and offers merging into the other speakers', async () => {
  const { DubSpeakerName } = await import('./dub-speaker-name');
  const onMerge = vi.fn();
  render(
    <DubSpeakerName
      jobId="job"
      speaker="Speaker 1"
      others={['Speaker 2']}
      disabled={false}
      onMerge={onMerge}
    />,
  );
  fireEvent.click(screen.getByRole('button', { name: 'segmentEditing.speaker_actions' }));
  fireEvent.click(await screen.findByText('segmentEditing.speaker_merge'));
  expect(onMerge).toHaveBeenCalledWith('Speaker 1', 'Speaker 2');
  fireEvent.click(screen.getByRole('button', { name: 'segmentEditing.speaker_actions' }));
  fireEvent.click(await screen.findByText('segmentEditing.speaker_rename'));
  const field = screen.getByRole('textbox');
  fireEvent.change(field, { target: { value: 'Host' } });
  fireEvent.blur(field);
  expect(screen.getByText('Host')).toBeTruthy();
});

it("draws only a line's own stretch of the source audio", () => {
  const peaks = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1];
  const { container } = render(<TimingWave peaks={peaks} start={2} end={5} duration={10} />);
  expect(container.querySelector('svg')).toHaveAttribute('viewBox', '0 0 1 3');
  cleanup();
  const empty = render(<TimingWave peaks={[]} start={0} end={1} duration={10} />);
  expect(empty.container.querySelector('svg')).toBeNull();
});
