import type { CatalogueModel } from './model-catalogue-query';
import { performanceTiers, type PerformanceTier } from '@/hooks/use-performance-profile';
import { modelDiskShortfall } from './model-disk-space';

const OMNIVOICE = 'k2-fsa/OmniVoice';
const WHISPER_BASE = 'Systran/faster-whisper-base';
const WHISPER_TURBO = 'deepdml/faster-whisper-large-v3-turbo-ct2';
const WHISPER_LARGE = 'Systran/faster-whisper-large-v3';
const MLX_WHISPER_LARGE = 'mlx-community/whisper-large-v3-mlx';
const PARAKEET_V3 = 'handy-computer/parakeet-tdt-0.6b-v3-gguf';
const COHERE_2 = 'handy-computer/cohere-transcribe-2.0-gguf';
const NLLB = 'facebook/nllb-200-distilled-600M';

export const performancePackRepos: Record<PerformanceTier, readonly string[]> = {
  fast: [OMNIVOICE, WHISPER_BASE, PARAKEET_V3],
  balanced: [OMNIVOICE, WHISPER_TURBO, PARAKEET_V3, COHERE_2],
  quality: [OMNIVOICE, WHISPER_LARGE, PARAKEET_V3, COHERE_2, NLLB],
  max: [OMNIVOICE, WHISPER_LARGE, PARAKEET_V3, COHERE_2, NLLB],
};

const onnxFallbacks: Readonly<Record<string, string>> = {
  [PARAKEET_V3]: 'csukuangfj/sherpa-onnx-whisper-tiny',
  [COHERE_2]: 'csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8',
};

const acceleratedVariants: Readonly<Record<string, string>> = {
  [WHISPER_LARGE]: MLX_WHISPER_LARGE,
};

export interface PerformanceModelPack {
  tier: PerformanceTier;
  models: CatalogueModel[];
  missing: CatalogueModel[];
  totalGb: number;
  downloadGb: number;
}

/** Resolve a pack against the target catalogue so unsupported host models never download. */
export function resolvePerformanceModelPack(
  models: CatalogueModel[],
  tier: PerformanceTier,
  nativeAsr = true,
): PerformanceModelPack {
  const byRepo = new Map(models.map((model) => [model.repo_id, model]));
  const selected = performancePackRepos[tier]
    .map((repoId) => {
      if (!nativeAsr && onnxFallbacks[repoId]) return byRepo.get(onnxFallbacks[repoId]);
      const accelerated = byRepo.get(acceleratedVariants[repoId] ?? '');
      return accelerated?.supported ? accelerated : byRepo.get(repoId);
    })
    .filter((model): model is CatalogueModel => Boolean(model?.supported));
  const missing = selected.filter((model) => !model.installed);
  return {
    tier,
    models: selected,
    missing,
    totalGb: selected.reduce((total, model) => total + model.size_gb, 0),
    downloadGb: missing.reduce((total, model) => total + model.size_gb, 0),
  };
}

/**
 * The pack to preselect: the preferred tier when its download fits the model
 * disk, else the largest smaller tier that fits, else the smallest tier.
 * Unknown free space keeps the preferred tier.
 */
export function largestFittingTier(
  models: CatalogueModel[],
  preferred: PerformanceTier,
  freeGb: number | null | undefined,
  headroomGb: number | null | undefined,
  nativeAsr = true,
): PerformanceTier {
  const candidates = performanceTiers.slice(0, performanceTiers.indexOf(preferred) + 1).reverse();
  return (
    candidates.find(
      (tier) =>
        !modelDiskShortfall(
          resolvePerformanceModelPack(models, tier, nativeAsr).downloadGb,
          freeGb,
          headroomGb,
        ),
    ) ?? performanceTiers[0]
  );
}
