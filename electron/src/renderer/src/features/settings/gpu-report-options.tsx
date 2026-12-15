import { useTranslation } from 'react-i18next';
import type { GpuReport } from './gpu-acceleration';

const OPTIONS = new Set([
  'vulkan_omnivoice',
  'vulkan_engines',
  'vulkan_engines_any',
  'rocm_windows_manual',
  'rocm_variant_linux',
  'rocm_device_access',
  'reinstall_cuda_torch',
  'update_nvidia_driver',
  'install_matching_torch',
]);

export function GpuReportOptions({ report }: { report: GpuReport }) {
  const { t } = useTranslation();
  const options = report.options.filter((option) => OPTIONS.has(option));
  if (!options.length) return null;
  const { params } = report;
  return (
    <div className="px-4 py-3">
      <h3 className="text-sm font-medium">{t('settings.gpu_report_options')}</h3>
      <ul className="mt-1 list-disc space-y-1 pl-5 text-sm text-muted-foreground">
        {options.map((option) => (
          <li key={option}>
            {option === 'vulkan_omnivoice'
              ? [
                  t('ggufQuant.target_vulkan', { device: params.gguf_device }),
                  t('modelSettings.models'),
                  t('engineSidebar.tts'),
                  params.gguf_engine,
                  t('profileIdentity.details'),
                  t('modelMaintenance.download'),
                  t('engines.selfTest'),
                ].join(' → ')
              : t('settings.gpu_report_option_' + option, params)}
          </li>
        ))}
      </ul>
    </div>
  );
}
