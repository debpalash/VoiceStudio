import { CheckIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { useTheme } from '@/hooks/use-theme';
import { type ThemeAppearance } from '@/lib/themes/t3-palettes';
import { AVAILABLE_PALETTES, paletteColors } from '@/lib/themes/theme-preferences';
import { cn } from '@/lib/utils';

export function PalettePicker({ appearance }: { appearance: ThemeAppearance }) {
  const { t } = useTranslation();
  const settings = useTheme();
  const options = [{ id: 'default', label: t('themeAppearance.default') }, ...AVAILABLE_PALETTES];
  return (
    <section className="px-3.5 py-2.5">
      <h3 id={`palette-${appearance}`} className="mb-1.5 text-sm font-medium">
        {t(`themeAppearance.${appearance}`)}
      </h3>
      <div
        role="group"
        aria-labelledby={`palette-${appearance}`}
        className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,10rem),1fr))] gap-1"
      >
        {options.map((option) => {
          const colors = paletteColors(option.id, appearance);
          const studio = `--studio-${appearance}`;
          const background = colors?.canvas ?? `var(${studio}-canvas)`;
          const sidebar = colors?.sidebar ?? `var(${studio}-sidebar)`;
          const accent = colors?.messageAction ?? `var(${studio}-action)`;
          const selected = settings[appearance] === option.id;
          return (
            <button
              type="button"
              key={option.id}
              aria-pressed={selected}
              onClick={() => settings.updateTheme({ [appearance]: option.id, mode: appearance })}
              className={cn(
                'flex min-h-9 min-w-0 items-center gap-2.5 rounded-lg border border-transparent px-2 py-1 text-start outline-none transition-colors hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring',
                selected && 'border-border bg-secondary',
              )}
            >
              <div
                aria-hidden="true"
                className="relative size-6 shrink-0 overflow-hidden rounded-full ring-1 ring-foreground/20"
                style={{ background }}
              >
                <span
                  className="absolute inset-y-0 start-0 w-1/3"
                  style={{ background: sidebar }}
                />
                <span
                  className="absolute end-0 bottom-0 size-3 rounded-ss-full"
                  style={{ background: accent }}
                />
              </div>
              <span className="min-w-0 flex-1 text-sm leading-tight font-medium [overflow-wrap:anywhere]">
                {option.label}
              </span>
              {selected && (
                <CheckIcon aria-hidden="true" className="size-4 shrink-0 text-foreground" />
              )}
            </button>
          );
        })}
      </div>
    </section>
  );
}
