import { render, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import { ModelBrandMark } from './model-brand';

it.each(['constructor', '__proto__'])('renders custom publisher %s', (publisher) => {
  render(<ModelBrandMark id={publisher + '/voice'} />);
  expect(screen.getByTitle(publisher)).toBeVisible();
});
