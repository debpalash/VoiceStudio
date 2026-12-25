import { renderHook } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { useGpuReading } from './use-gpu-reading';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

const missing = { gpu_utilization: null, vram: 0, total_vram: 0 };

it('treats a Vulkan subprocess outside CPU PyTorch as unmeasured, without a zero bar or 0 GB', () => {
  const { result } = renderHook(() => useGpuReading(missing));
  expect(result.current).toEqual({
    value: 'performanceHardware.usageUnavailable',
    percent: null,
    memory: undefined,
  });
});

it('preserves a measured zero percent and zero used VRAM', () => {
  const { result } = renderHook(() =>
    useGpuReading({ ...missing, gpu_utilization: 0, total_vram: 8 }),
  );
  expect(result.current).toEqual({ value: '0%', percent: 0, memory: '0.0 / 8.0 GB' });
});

it.each([
  [4, 8, '4.0 / 8.0 GB'],
  [2, 0, '2.0 GB'],
])(
  'labels app memory (%s of %s) without guessing utilization from it',
  (vram, total_vram, text) => {
    const { result } = renderHook(() => useGpuReading({ ...missing, vram, total_vram }));
    expect(result.current.percent).toBeNull();
    expect(result.current.memory).toBe(`performanceHardware.appVram ${text}`);
  },
);

it.each([
  [2, 0, 'performanceHardware.appVram 2.0 GB'],
  [4, 8, '4.0 / 8.0 GB'],
])(
  'labels memory (%s of %s) beside a measured percentage only when it is app-only',
  (vram, total_vram, memory) => {
    const { result } = renderHook(() =>
      useGpuReading({ gpu_utilization: 37, vram, total_vram }),
    );
    expect(result.current).toEqual({ value: '37%', percent: 37, memory });
  },
);
