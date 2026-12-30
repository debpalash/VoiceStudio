import type { ComponentProps } from 'react';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import '@/i18n';
import { SetupLocation } from './setup-options';

afterEach(cleanup);
type Props = ComponentProps<typeof SetupLocation>;

function show(runtimeStorage: Props['status']['runtimeStorage']) {
  const status = {
    stage: 'setup_required',
    runtimePath: '/app/runtime',
    logTail: [],
    runtimeStorage,
  };
  render(<SetupLocation {...({ status, disabled: false } as unknown as Props)} />);
}

it('names a kept data folder without claiming where models and temp files go', () => {
  show({ data: '/drive-e/data' });
  expect(screen.getByTitle('/drive-e/data')).toBeInTheDocument();
  expect(screen.queryByText('Models')).toBeNull();
  expect(screen.getByText('Python runtime and AI libraries.')).toBeInTheDocument();
});

it('lists every folder of a chosen location', () => {
  show({ data: '/drive-e/data', models: '/drive-e/models', temp: '/drive-e/tmp' });
  for (const folder of ['data', 'models', 'tmp'])
    expect(screen.getByTitle('/drive-e/' + folder)).toBeInTheDocument();
});
