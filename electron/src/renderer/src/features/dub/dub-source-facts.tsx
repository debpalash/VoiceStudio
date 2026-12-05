import type { ComponentType } from 'react';
import { CaptionsIcon, MicIcon, MusicIcon, VolumeOffIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';

/**
 * A prepared source's settings, one quiet line each. The dub language is not
 * repeated here: the Dub into step below picks and shows it.
 */
export function DubSourceFacts({
  spoken,
  subtitles,
  keepsBackground,
}: {
  spoken: string;
  subtitles: string;
  keepsBackground: boolean;
}) {
  const { t } = useTranslation();
  const rows: [ComponentType<{ className?: string }>, string, string][] = [
    [MicIcon, t('dub.source_language'), spoken],
    [CaptionsIcon, t('dub.flow_srt_language'), subtitles],
  ];
  const Background = keepsBackground ? MusicIcon : VolumeOffIcon;
  return (
    <div
      data-slot="dub-source-facts"
      className="space-y-1.5 rounded-lg bg-muted/25 px-2.5 py-2 text-xs"
    >
      <dl className="space-y-1.5">
        {rows.map(([Icon, label, value]) => (
          <div key={label} className="flex min-w-0 items-center gap-2">
            <dt className="flex min-w-0 flex-1 items-center gap-2 text-muted-foreground">
              <Icon aria-hidden="true" className="size-3.5 shrink-0" />
              <span className="truncate">{label}</span>
            </dt>
            <dd className="max-w-40 truncate text-end font-medium" title={value}>
              {value}
            </dd>
          </div>
        ))}
      </dl>
      <p className="flex min-w-0 items-center gap-2 text-muted-foreground">
        <Background aria-hidden="true" className="size-3.5 shrink-0" />
        <span className="truncate">
          {t(keepsBackground ? 'dub.flow_background_yes' : 'dub.flow_background_no')}
        </span>
      </p>
    </div>
  );
}
