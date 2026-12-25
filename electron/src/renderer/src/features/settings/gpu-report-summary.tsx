import { useTranslation } from 'react-i18next';
import type { GpuReport } from './gpu-acceleration';

// The set of codes the backend can emit (core/gpu_report.py). Anything else
// falls back to the generic key so a newer backend never renders a raw key.
const STATES = new Set([
  'accelerated',
  'accelerated_caveat',
  'pinned_cpu',
  'no_gpu',
  'probe_failed',
  'amd_cuda_build',
  'amd_cpu_build',
  'amd_rocm_no_device',
  'nvidia_cpu_build',
  'nvidia_cuda_unavailable',
  'nvidia_rocm_build',
  'intel_unsupported',
  'kernels_missing',
  'kernels_missing_legacy',
]);

/** OS inventory, PyTorch readiness and native enumeration answer different questions. */
export function GpuReportSummary({ report }: { report: GpuReport }) {
  const { t } = useTranslation();
  const platform =
    report.platform === 'win32' ? 'Windows' : report.platform === 'linux' ? 'Linux' : null;
  const gguf = report.engines?.find((e) => e.id === 'omnivoice-gguf' && e.available);
  const native = gguf?.vulkan;
  const source =
    native?.source === 'ggml'
      ? 'ggml-vulkan'
      : native?.source === 'vulkaninfo'
        ? 'vulkaninfo'
        : null;
  let state = STATES.has(report.state) ? report.state : 'unknown';
  // The legacy Intel string says every engine uses CPU, even with native Vulkan.
  if (state === 'intel_unsupported' && source) state = 'no_gpu';
  return (
    <dl id="gpu-report-summary" className="space-y-3 break-words px-4 py-3 text-sm">
      {platform && (
        <div>
          <dt className="font-medium">{t('settings.gpu_report_summary', { platform })}</dt>
          <dd className="text-muted-foreground">
            {report.gpus.length
              ? report.gpus
                  .map((gpu) => (gpu.vram_gb ? `${gpu.name} (${gpu.vram_gb} GB)` : gpu.name))
                  .join(', ')
              : t('settings.gpu_report_no_gpu_found')}
          </dd>
        </div>
      )}
      <div>
        <dt className="font-medium">PyTorch {report.torch?.version}</dt>
        <dd className="text-muted-foreground">
          {t('settings.gpu_report_state_' + state, {
            ...report.params,
            torch: report.torch?.version ?? report.torch?.kind ?? '',
          })}
        </dd>
      </div>
      {gguf &&
        (source ||
          (platform && gguf.code === 'unknown') ||
          report.options.includes('vulkan_omnivoice')) && (
          <div>
            <dt className="font-medium">
              {gguf.name} · {source ?? 'Vulkan'}
            </dt>
            <dd className="text-muted-foreground">
              {source && native?.name
                ? t('settings.gpu_report_vulkan_detected', { device: native.name })
                : t('settings.gpu_report_state_unknown')}
            </dd>
          </div>
        )}
    </dl>
  );
}
