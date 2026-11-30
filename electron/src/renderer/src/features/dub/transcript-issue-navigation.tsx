import { ChevronDownIcon, ChevronUpIcon } from 'lucide-react';
import { useLayoutEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import type { DubSegment } from './dub-session';
import { getDubTranslationError } from './transcript-issues';

// Match the warnings shown on transcript rows. A segment with several warnings
// is one stop, and resolved warnings disappear with the current session state.
function hasTranscriptIssue(segment: DubSegment, language?: string) {
  return Boolean(
    getDubTranslationError(segment, language) ||
    segment.translate_degraded ||
    segment.plan?.status === 'tight' ||
    segment.plan?.status === 'impossible' ||
    segment.fit_status?.status === 'overflows' ||
    (segment.fit_status?.audio_rate || 1) > 1.5 ||
    segment.qc_flagged,
  );
}

export function TranscriptIssueNavigation({
  segments,
  language,
  selectedId,
  disabled,
  onSelect,
}: {
  segments: DubSegment[];
  language?: string;
  selectedId: string | null;
  disabled: boolean;
  onSelect: (id: string) => void;
}) {
  const { t } = useTranslation();
  const issues = segments.flatMap((segment, index) =>
    hasTranscriptIssue(segment, language) ? [index] : [],
  );
  const selectedIndex = segments.findIndex((segment) => segment.id === selectedId);
  const position = issues.indexOf(selectedIndex);
  // Compare transcript positions rather than a stored issue index: an edit can
  // resolve the selected issue without skipping the next remaining warning.
  const next = issues.find((index) => index > selectedIndex) ?? issues[0];
  const previous = issues.findLast((index) => index < selectedIndex) ?? issues.at(-1);
  const hasIssues = issues.length > 0;
  const status = useRef<HTMLSpanElement>(null);
  const focusWithin = useRef(false);
  useLayoutEffect(() => {
    if (!hasIssues) {
      if (focusWithin.current && document.activeElement === document.body) status.current?.focus();
      focusWithin.current = false;
    }
  }, [hasIssues]);
  return (
    <div
      role={hasIssues ? 'group' : undefined}
      aria-label={hasIssues ? t('dubWorkspace.transcriptIssues') : undefined}
      onFocusCapture={() => { focusWithin.current = hasIssues; }}
      onBlurCapture={(event) => {
        const group = event.currentTarget;
        if (event.relatedTarget && !group.contains(event.relatedTarget))
          focusWithin.current = false;
        if (!event.relatedTarget) {
          queueMicrotask(() => {
            if (!group.contains(document.activeElement)) focusWithin.current = false;
          });
        }
      }}
      className={
        hasIssues
          ? 'col-span-full mt-1 flex min-w-0 flex-wrap items-center gap-1 border-t border-border/50 pt-1'
          : 'contents'
      }
    >
      <span
        role="status"
        ref={status}
        tabIndex={-1}
        aria-atomic="true"
        className={hasIssues ? 'mr-auto px-2 text-xs tabular-nums text-muted-foreground' : 'sr-only'}
      >
        {position < 0
          ? t('dubWorkspace.issueCount', { total: issues.length })
          : t('dubWorkspace.issuePosition', { current: position + 1, total: issues.length })}
      </span>
      {hasIssues && (
        <>
          <Button
            size="sm"
            variant="ghost"
            disabled={disabled}
            onClick={() => previous !== undefined && onSelect(segments[previous].id)}
          >
            <ChevronUpIcon />
            {t('dubWorkspace.previousIssue')}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            disabled={disabled}
            onClick={() => next !== undefined && onSelect(segments[next].id)}
          >
            <ChevronDownIcon />
            {t('dubWorkspace.nextIssue')}
          </Button>
        </>
      )}
    </div>
  );
}
