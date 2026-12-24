import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { DubActionFooter, type DubActionFooterProps } from './dub-action-footer';

vi.mock('react-i18next', async (original) => ({
  ...(await original<typeof import('react-i18next')>()),
  useTranslation: () => ({ t: (key: string) => key }),
}));

afterEach(cleanup);

const show = (props: Partial<DubActionFooterProps> & { recovery?: string; text?: string }) => {
  const { recovery, text = 'Hola', ...rest } = props;
  render(
    <DubActionFooter
      session={
        {
          phase: 'done',
          recovery: recovery ?? null,
          segments: [{ id: 'a', start: 0, end: 1, text }],
          tracks: [],
        } as never
      }
      busy={false}
      code="es"
      stage=""
      progressPercent={null}
      incrementalPlan={{ stale: ['a'], fresh: [] }}
      generateTargets={vi.fn()}
      batchTargetCount={2}
      ttsBlocker={null}
      batchTranslationBlock={undefined}
      batchTranslationsReady
      textReady
      {...rest}
    />,
  );
  return {
    batch: screen.getByRole('button', { name: 'dub.generate_dub_multi' }),
    changed: screen.getByRole('button', { name: 'dub.regen_changed' }),
  };
};

it.each([
  [{ recovery: 'generating' }, 'disabledReason.recovery_pending'],
  [{ code: undefined }, 'disabledReason.language_required'],
  [{ ttsBlocker: 'engine' as const }, 'engines.none_ready_title'],
])('says why the dub cannot be generated: %o', (props, reason) => {
  for (const button of Object.values(show(props))) {
    expect(button).toBeDisabled();
    expect(button).toHaveAccessibleDescription(reason);
  }
});

it.each([
  [{ batchTranslationBlock: 'set up a translator' }, 'set up a translator'],
  [
    { batchTranslationsReady: false, textReady: false, text: ' ' },
    'disabledReason.text_required',
  ],
])('says why several languages cannot be generated: %o', (props, reason) => {
  const { batch, changed } = show(props);
  expect(batch).toBeDisabled();
  expect(batch).toHaveAccessibleDescription(reason);
  expect(changed).toBeEnabled();
});

it('leaves both buttons usable when nothing is in the way', () => {
  for (const button of Object.values(show({}))) {
    expect(button).toBeEnabled();
    expect(button).not.toHaveAccessibleDescription();
  }
});
