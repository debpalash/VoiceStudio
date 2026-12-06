import type { ComponentType } from 'react';
import { CaptionsIcon, MicIcon, MusicIcon } from 'lucide-react';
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
    [MusicIcon, t('dub.keep_background'), t(keepsBackground ? 'common.yes' : 'common.no')],
  ];
  return (
    <div data-slot="dub-source-facts" className="text-xs">
      <dl>
        {rows.map(([Icon, label, value]) => (
          <div key={label} className="flex min-h-7 min-w-0 items-center gap-2">
            <dt className="flex min-w-0 flex-1 items-center gap-2 text-muted-foreground">
              <Icon aria-hidden="true" className="size-3.5 shrink-0" />
              <span className="truncate">{label}</span>
            </dt>
            <dd className="max-w-40 truncate text-end text-foreground" title={value}>
              {value}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
