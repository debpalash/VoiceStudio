import { AudioWaveformIcon, CpuIcon } from 'lucide-react';
import { modelBrand } from './model-brand-info';
/** See marks/README.md for sources. Repository namespaces identify publishers. */
const marks = import.meta.glob<string>('./marks/*.{svg,png}', { eager: true, import: 'default' });

export function ModelBrandMark({ id }: { id: string }) {
  const [name, mark] = modelBrand(id);
  const EngineIcon =
    id.startsWith('audiocpp') || id.startsWith('audio-cpp/')
      ? CpuIcon
      : id === 'gpt-sovits'
        ? AudioWaveformIcon
        : null;
  const words = name
    .replace(/([a-z])([A-Z])/g, '$1 $2')
    .split(/[^\p{L}\p{N}]+/u)
    .filter(Boolean);
  const initials = (
    words.length > 1
      ? words
          .slice(0, 2)
          .map((w) => w[0])
          .join('')
      : name.slice(0, 2)
  ).toUpperCase();
  const tones = ['bg-indigo-500/12', 'bg-emerald-500/12', 'bg-cyan-500/12', 'bg-amber-500/12'];
  const tone = tones[(name.charCodeAt(0) + name.length) % tones.length];
  return (
    <span
      title={name}
      aria-hidden="true"
      className={`grid size-6 shrink-0 place-items-center rounded-md text-[10px] font-semibold ring-1 ring-inset ring-foreground/10 ${mark ? 'bg-white' : tone}`}
    >
      {mark ? (
        <img
          alt=""
          src={marks[`./marks/${mark}.svg`] ?? marks[`./marks/${mark}.png`]}
          className="size-[18px] object-contain"
        />
      ) : EngineIcon ? (
        <EngineIcon className="size-3.5" />
      ) : (
        initials
      )}
    </span>
  );
}
