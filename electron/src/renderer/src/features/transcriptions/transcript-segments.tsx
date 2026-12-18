import { useMemo, useState, type RefObject } from 'react';
import { useTranslation } from 'react-i18next';
import { segTimeRange } from '@shared/utils/transcriptionFormat';
import { VirtualList } from '@/components/virtual-list';

type Segment = Parameters<typeof segTimeRange>[0] & { text?: string; speaker?: string | null };

/**
 * The collapsible per-segment transcript. Rows mount only while the section is
 * open, and a long transcript windows its rows instead of mounting thousands.
 */
export function TranscriptSegments({
  segments,
  scrollRef,
}: {
  segments: readonly NonNullable<Segment>[];
  scrollRef: RefObject<HTMLElement | null>;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const rows = useMemo(() => segments.map((segment, index) => ({ segment, index })), [segments]);
  return (
    <details
      className="border-t border-border/40 pt-4 text-sm"
      onToggle={(event) => setOpen((event.currentTarget as HTMLDetailsElement).open)}
    >
      <summary className="cursor-pointer text-muted-foreground">
        {t('transcriptions.segments_title')}
      </summary>
      {open && (
        <div className="mt-3">
          <VirtualList
            items={rows}
            scrollRef={scrollRef}
            getKey={(row) => row.index}
            estimateSize={28}
            rowClassName="pb-3"
            renderRow={({ segment }) => (
              <p className="flex flex-wrap items-baseline gap-x-3 leading-6">
                <span className="rounded bg-muted/40 px-2 py-0.5 font-mono text-xs tabular-nums text-muted-foreground">
                  {segTimeRange(segment)}
                </span>
                {segment.speaker ? (
                  <span className="mr-2 font-medium text-foreground">{segment.speaker}</span>
                ) : null}
                <span dir="auto" className="min-w-32 flex-1 [overflow-wrap:anywhere]">
                  {segment.text}
                </span>
              </p>
            )}
          />
        </div>
      )}
    </details>
  );
}
