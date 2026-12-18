import {
  EraserIcon,
  FileAudioIcon,
  SplitIcon,
  AudioLinesIcon,
  AudioWaveformIcon,
  GitCompareArrowsIcon,
  SparklesIcon,
  TargetIcon,
  ActivityIcon,
} from 'lucide-react';
export const tools = [
  {
    id: 'direction',
    label: 'directorial_ai',
    description: 'directorial_desc',
    action: 'parse',
    icon: SparklesIcon,
  },
  {
    id: 'rate-fit',
    label: 'speech_rate_fit',
    description: 'speech_rate_desc',
    action: 'fit',
    icon: TargetIcon,
  },
  {
    id: 'probe',
    label: 'probe_file',
    description: 'probe_desc',
    action: 'probe',
    icon: ActivityIcon,
  },
] as const;
export type Tool = (typeof tools)[number];
export type ToolId = (typeof cards)[number]['id'];
export const cards = [
  ...tools.map((tool) => ({
    ...tool,
    label: 'tools.' + tool.label,
    description: 'tools.' + tool.description,
  })),
  {
    id: 'compare',
    label: 'compare.title',
    description: 'tools.compare_desc',
    icon: GitCompareArrowsIcon,
  },
  {
    id: 'convert',
    label: 'tools.changer',
    description: 'tools.changer_desc',
    icon: AudioWaveformIcon,
  },
  { id: 'effects', label: 'sfx.title', description: 'tools.effects_desc', icon: AudioLinesIcon },
  { id: 'cleanup', label: 'tools.cleanup', description: 'tools.cleanup_desc', icon: EraserIcon },
  { id: 'converter', label: 'tools.converter', description: 'tools.converter_desc', icon: FileAudioIcon },
  { id: 'separate', label: 'tools.separate', description: 'tools.separate_desc', icon: SplitIcon },
] as const;
