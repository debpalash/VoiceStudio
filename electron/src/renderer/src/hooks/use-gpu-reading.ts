import { useTranslation } from 'react-i18next';
import type { DeviceUsage } from './use-device-usage';

type Sample = Pick<DeviceUsage, 'gpu_utilization' | 'vram' | 'total_vram'>;

/** PyTorch allocations cannot measure a separate Vulkan process. */
export function useGpuReading(sample?: Sample, digits = 1) {
  const { t } = useTranslation();
  const percent = sample?.gpu_utilization ?? null;
  const value =
    percent == null ? t('performanceHardware.usageUnavailable') : `${Math.round(percent)}%`;
  let memory: string | undefined;
  if (sample && (sample.total_vram > 0 || sample.vram > 0)) {
    const total = sample.total_vram > 0 ? ` / ${sample.total_vram.toFixed(digits)}` : '';
    const label = percent == null ? `${t('performanceHardware.appVram')} ` : '';
    memory = `${label}${sample.vram.toFixed(digits)}${total} GB`;
  }
  return { percent, value, memory };
}
