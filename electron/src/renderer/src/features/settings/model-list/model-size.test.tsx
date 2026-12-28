import { render } from '@testing-library/react';
import { expect, it } from 'vitest';
import type { CatalogueModel } from '../model-catalogue-query';
import { ModelSize } from './model-actions';

const model = (extra: Partial<CatalogueModel>) =>
  ({ repo_id: 'maker/voice', size_gb: 3.27, ...extra }) as CatalogueModel;

it('shows what is on disk next to the full size while a download is unfinished', () => {
  const { container } = render(
    <ModelSize model={model({ incomplete: true, size_on_disk_bytes: 29 * 1024 })} />,
  );
  expect(container.textContent).toBe('29 KB / 3.27 GB');
});

it('shows only the full size otherwise', () => {
  const { container } = render(<ModelSize model={model({})} />);
  expect(container.textContent).toBe('3.27 GB');
});

it('shows what is on disk when the full size is unknown', () => {
  const { container } = render(
    <ModelSize
      model={model({ incomplete: true, size_on_disk_bytes: 512 * 1024 ** 2, size_gb: undefined })}
    />,
  );
  expect(container.textContent).toBe('512.0 MB');
});

it('shows only the full size while nothing is on disk yet', () => {
  const { container } = render(
    <ModelSize model={model({ incomplete: true, size_on_disk_bytes: 0 })} />,
  );
  expect(container.textContent).toBe('3.27 GB');
});
