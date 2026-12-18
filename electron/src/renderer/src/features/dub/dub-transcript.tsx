import { useState } from 'react';
import { DubIssuesPanel } from './dub-issues';
import { DubGenerationReview } from './dub-generation-review';
import { EngineNotice } from '@/components/engine-notice';
import { dubSourceLanguage } from './source-language';
import { PasteTranslation } from './paste-translation';
import { GlossaryPanel } from './glossary-panel';
import { DubCueJump } from './dub-cue-jump';
import { SegmentFindBar } from './segment-find-bar';
import { DubFindToggle } from './dub-find-toggle';
import { CheckpointBanner } from './checkpoint-banner';
import { useTranslation } from 'react-i18next';
import { HeadphonesIcon, ListIcon, RowsIcon, XIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { WaveformPlayer } from '@/components/waveform-player';
import { getPlaybackSeekId, requestPlaybackRange } from '@/lib/audio/playback-clock';
import { cn } from '@/lib/utils';
import { mergeDubSegment, applyDubTranslationRows, dubSession } from './dub-session';
import type { DubTranscriptProps } from './dub-transcript-props';
import { DubTranscriptToolbar } from './dub-transcript-toolbar';
import { DubRecoveryBanner } from './dub-recovery-banner';
import { DubTranscriptStatus } from './dub-transcript-status';
import { DubBulkEditBar } from './dub-bulk-edit-bar';
import { DubTranscriptRow } from './dub-transcript-row';
import { DubTimingRow } from './dub-timing-row';
import { DubReviewProgress } from './dub-review-controls';
import { reviewScope } from './dub-review';
import { useDubOnsets } from './use-dub-onsets';
import { dubCueEditDuration } from './dub-cue-playback';
import {
  readTranscriptView,
  storeTranscriptView,
  useListForOpenLine,
  type TranscriptView,
} from './transcript-view';
import { useAfterPaint } from '@/hooks/use-after-paint';
import { Skeleton } from '@/components/ui/skeleton';

export type { DubTranscriptProps } from './dub-transcript-props';

export function DubTranscript({
  actions,
  actionsInSetup,
  translate,
  activeTranslationProgress,
  batchTargets,
  batchTranslationBlock,
  busy,
  canRestoreOriginal,
  canSeekTrack,
  cancelling,
  capturePreviewPosition,
  checkpoint,
  clearAuditions,
  code,
  compact,
  cueRangeForTrack,
  cursors,
  demoDismissed,
  editHistory,
  editingSegmentId,
  errorMessage,
  executeGeneration,
  expandedSegmentId,
  failedSpeechRow,
  failedSpeechSegmentId,
  failedTranslationCount,
  find,
  generateTargets,
  generationReview,
  glossaryLabel,
  glossaryOpen,
  guide,
  hasMonitor,
  input,
  inspector,
  installedAsrModel,
  issueSeverities,
  landing,
  livePreview,
  livePreviewEnabled,
  localSource,
  mainScroll,
  mainScrollContent,
  narrationPending,
  openCueOptions,
  pasteTranslationOpen,
  pendingCueRange,
  playbackSource,
  preview,
  previewDubSegment,
  previewPlayer,
  previewTracks,
  previewingSegmentId,
  profiles,
  provider,
  qcRunning,
  readinessMessage,
  readySpeechIds,
  recoverWithInstalledAsr,
  recoveringAsr,
  regenerationBlock,
  retryTranslationReady,
  reviewOptions,
  sampleDownloadAbort,
  seekToSegment,
  segmentList,
  segmentPreview,
  segmentScrollMargin,
  segmentVirtualizer,
  selectTranscriptSegment,
  selectedSegmentId,
  selectedSegmentIds,
  session,
  setClipCue,
  setDemoDismissed,
  setDismissedCheckpoints,
  setEditingSegmentId,
  setExpandedSegmentId,
  setGenerationReview,
  setGlossaryCount,
  setGlossaryOpen,
  setLivePreviewEnabled,
  setPasteTranslationOpen,
  setPreview,
  setSegmentPreview,
  setSelectedSegmentId,
  setSelectedSegmentIds,
  source,
  sourcePanel,
  speakers,
  splitAtCursor,
  startUpload,
  target,
  verificationPublication,
  verifyDub,
  workflow,
}: DubTranscriptProps) {
  // Search opens from the toolbar or Ctrl/Cmd+F; Escape or the toggle closes and clears it.
  const [findOpen, setFindOpen] = useState(false);
  const closeFind = () => {
    setFindOpen(false);
    find.bar.onQuery('');
    find.bar.onReplacement('');
  };
  // The same lines as a list to edit, or as a timeline: time runs down the page.
  const [view, setView] = useState<TranscriptView>(readTranscriptView);
  const showView = (next: TranscriptView, revealId = selectedSegmentId) => {
    if (next === view) return;
    storeTranscriptView(next);
    // Nothing stays open behind the timeline, so opening any line later shows it.
    if (next === 'timeline') {
      setEditingSegmentId(null);
      setExpandedSegmentId(null);
    }
    // Rows change height between views; drop the sizes measured for the other one.
    segmentVirtualizer.measure();
    setView(next);
    const index = session.segments.findIndex((segment) => segment.id === revealId);
    if (index >= 0)
      requestAnimationFrame(() =>
        segmentVirtualizer.scrollToIndex(index, { align: 'center', behavior: 'instant' }),
      );
  };
  useListForOpenLine(view, editingSegmentId ?? expandedSegmentId, (id) => showView('list', id));
  // The Timeline view draws the source audio along each line; nothing is fetched for the list.
  const wave = useDubOnsets(
    session.jobId,
    view === 'timeline' &&
      !session.subtitleOnly &&
      session.segments.length > 0 &&
      ['editing', 'done'].includes(session.phase),
  );
  const mediaDuration = dubCueEditDuration(session);
  // Rows are the heaviest part of Dubbing; the page frame paints first.
  const rowsReady = useAfterPaint();
  const { t } = useTranslation();
  return (
    <section
      className="@container/script dub-script-pane relative flex min-w-0 min-h-0 flex-1 flex-col"
      aria-label={t('dub.transcript')}
    >
      {/* The guide and its next-step panels scroll inside one band
      that shrinks first, so a short window keeps the transcript. */}
      <div data-slot="dub-flow-panels" className="max-h-[45%] min-h-0 shrink overflow-y-auto">
        {segmentPreview && segmentPreview.jobId === session.jobId && (
          <section className="space-y-2 studio-panel p-3">
            <div className="flex items-center gap-2 text-xs font-medium">
              <HeadphonesIcon className="size-3.5 text-primary" />
              <span className="mr-auto">{t('dub.live_preview')}</span>
              <Button
                size="icon-xs"
                variant="ghost"
                aria-label={t('common.close')}
                onClick={() => setSegmentPreview(null)}
              >
                <XIcon />
              </Button>
            </div>
            <WaveformPlayer
              key={segmentPreview.url}
              src={segmentPreview.url}
              source="dub-segment-preview"
              autoPlay
              compact
            />
          </section>
        )}
        {!hasMonitor && workflow}
      </div>
      <DubGenerationReview
        open={Boolean(reviewOptions)}
        session={session}
        targets={
          reviewOptions?.regenOnly?.length ? [{ lang: target, code: code || '' }] : batchTargets
        }
        options={reviewOptions || {}}
        readinessMessage={
          readinessMessage ?? (reviewOptions?.regenOnly?.length ? undefined : batchTranslationBlock)
        }
        onClose={() => setGenerationReview(null)}
        onFix={(id) => {
          setGenerationReview(null);
          openCueOptions(id);
        }}
        onConfirm={() => {
          setGenerationReview(null);
          if (
            reviewOptions &&
            (!generationReview?.segments || generationReview.segments === dubSession.state.segments)
          )
            void executeGeneration(reviewOptions.regenOnly);
        }}
      />

      {session.segments.length > 0 && (
        <DubTranscriptToolbar
          activeTranslationProgress={activeTranslationProgress}
          batchTargets={batchTargets}
          busy={busy}
          canRestoreOriginal={canRestoreOriginal}
          cancelling={cancelling}
          clearAuditions={clearAuditions}
          code={code}
          editHistory={editHistory}
          failedTranslationCount={failedTranslationCount}
          glossaryLabel={glossaryLabel}
          glossaryOpen={glossaryOpen}
          livePreviewEnabled={livePreviewEnabled}
          narrationPending={narrationPending}
          pasteTranslationOpen={pasteTranslationOpen}

          provider={provider}
          qcRunning={qcRunning}
          retryTranslationReady={retryTranslationReady}
          selectTranscriptSegment={selectTranscriptSegment}
          selectedSegmentId={selectedSegmentId}
          selectedSegmentIds={selectedSegmentIds}
          session={session}
          setGlossaryOpen={setGlossaryOpen}
          setLivePreviewEnabled={setLivePreviewEnabled}
          setPasteTranslationOpen={setPasteTranslationOpen}
          setSelectedSegmentIds={setSelectedSegmentIds}
          target={target}
          verificationPublication={verificationPublication}
          verifyDub={verifyDub}
          navigation={
            <>
              <DubCueJump
                key={session.jobId}
                count={session.segments.length}
                selectedIndex={session.segments.findIndex(
                  (segment) => segment.id === selectedSegmentId,
                )}
                onJump={(index) => selectTranscriptSegment(session.segments[index].id)}
              />
              <DubReviewProgress
                segments={session.segments}
                scope={reviewScope(session.jobId, code)}
                selectedId={selectedSegmentId}
                onSelect={selectTranscriptSegment}
              />
            </>
          }
          findToggle={
            <DubFindToggle
              open={findOpen || Boolean(find.bar.query)}
              onOpenChange={(open) => (open ? setFindOpen(true) : closeFind())}
            />
          }
        />
      )}
      {session.segments.length > 0 && (
        <div
          role="group"
          aria-label={t('dub.transcript')}
          data-slot="dub-transcript-view"
          className="flex shrink-0 flex-wrap items-center gap-1 border-b border-border/50 bg-muted/15 px-3 py-1"
        >
          {(['list', 'timeline'] as const).map((mode) => (
            <Button
              key={mode}
              size="xs"
              variant={view === mode ? 'secondary' : 'ghost'}
              aria-pressed={view === mode}
              aria-label={t(`segmentEditing.view_${mode}`)}
              title={t(`segmentEditing.view_${mode}`)}
              onClick={() => showView(mode)}
            >
              {mode === 'list' ? <ListIcon aria-hidden="true" /> : <RowsIcon aria-hidden="true" />}
              {t(`segmentEditing.view_${mode}`)}
            </Button>
          ))}
        </div>
      )}
      {session.segments.length > 0 && (findOpen || find.bar.query) && (
        <div
          className="flex shrink-0 items-center border-b border-border/50 bg-muted/15"
          onKeyDown={(event) => {
            if (event.key !== 'Escape' || event.defaultPrevented) return;
            event.preventDefault();
            closeFind();
          }}
        >
          <SegmentFindBar
            {...find.bar}
            autoFocus
            canReplace={find.bar.canReplace && !busy && !session.recovery}
            canReplaceAll={find.bar.canReplaceAll && !busy && !session.recovery}
          />
        </div>
      )}
      <div className="relative flex min-h-0 flex-1 flex-col">
        <div
          ref={mainScroll}
          data-slot="dub-transcript-scroll"
          className={cn(
            // A floor for the segment list: toolbar and footer never squeeze it away.
            'studio-scrollbar min-h-24 flex-1 overflow-y-auto overscroll-contain pb-20 ps-2 pe-4 @min-[48rem]/script:ps-4 @min-[48rem]/script:pe-8',
            session.segments.length > 0 ? 'pt-3' : 'pt-5',
          )}
        >
          <div ref={mainScrollContent}>
            <DubIssuesPanel
              session={session}
              disabled={busy || Boolean(session.recovery)}
              onFocus={openCueOptions}
              onRegenerate={(id) => generateTargets([id])}
              regenerationBlocked={regenerationBlock}
              canListen={(cue) => Boolean(code && cueRangeForTrack(code, cue))}
              onListen={
                code && guide.audioReady && previewTracks.includes(code) && canSeekTrack(code)
                  ? (id) => {
                      if (preview !== code) {
                        capturePreviewPosition();
                        pendingCueRange.current = {
                          cueId: id,
                          seekId: getPlaybackSeekId(playbackSource),
                          track: code,
                        };
                        setPreview(code);
                        return;
                      }
                      const bounds = cueRangeForTrack(
                        code,
                        session.segments.find((cue) => cue.id === id),
                      );
                      if (!bounds) return;
                      const player = previewPlayer.current;
                      if (!player?.readyState) {
                        pendingCueRange.current = {
                          cueId: id,
                          seekId: getPlaybackSeekId(playbackSource),
                          track: code,
                        };
                        return;
                      }
                      if (Number.isFinite(player.duration) && bounds.start >= player.duration)
                        return;
                      pendingCueRange.current = null;
                      requestPlaybackRange(
                        playbackSource,
                        bounds.start,
                        bounds.end,
                        preview,
                        source,
                      );
                    }
                  : undefined
              }
              onMerge={(id, direction) => {
                // Merge previous keeps the earlier row; follow whichever row survives.
                const kept = mergeDubSegment(id, direction) ?? id;
                setExpandedSegmentId(kept);
                selectTranscriptSegment(kept);
              }}
            />
            {session.recovery && !busy && (
              <DubRecoveryBanner
                input={input}
                installedAsrModel={installedAsrModel}
                recoverWithInstalledAsr={recoverWithInstalledAsr}
                recoveringAsr={recoveringAsr}
                session={session}
              />
            )}
            <DubTranscriptStatus
              sourcePanel={sourcePanel}
              busy={busy}
              demoDismissed={demoDismissed}
              errorMessage={errorMessage}
              failedSpeechRow={failedSpeechRow}
              failedSpeechSegmentId={failedSpeechSegmentId}
              input={input}
              landing={landing}
              localSource={localSource}
              openCueOptions={openCueOptions}
              sampleDownloadAbort={sampleDownloadAbort}
              session={session}
              setDemoDismissed={setDemoDismissed}
              startUpload={startUpload}
            />
            <div className="w-full space-y-4">
              <div
                data-slot="dub-transcript-strip"
                className="divide-y divide-border/50 overflow-hidden rounded-lg border border-border/60 bg-muted/15 empty:hidden"
              >
                {/* The "done" stage only: earlier stages' next steps are the footer's own buttons. */}
                {checkpoint &&
                  !session.recovery &&
                  (!guide.audioReady ||
                    session.segments.some((s) => s.fit_status?.status === 'overflows')) && (
                    <CheckpointBanner
                      timingWarnings={
                        session.segments.filter(
                          (segment) => segment.fit_status?.status === 'overflows',
                        ).length
                      }
                      onDismiss={() =>
                        setDismissedCheckpoints((current) => new Set(current).add(checkpoint.id))
                      }
                    />
                  )}
                {!landing && (
                  <EngineNotice
                    operation="dub"
                    compact
                    className="rounded-none border-0 bg-transparent"
                  />
                )}
              </div>
              {pasteTranslationOpen && code && session.segments.length > 0 && (
                <PasteTranslation
                  segments={session.segments}
                  disabled={busy || Boolean(session.recovery)}
                  onClose={() => setPasteTranslationOpen(false)}
                  onApply={(rows) => applyDubTranslationRows(code, rows)}
                />
              )}
              {glossaryOpen && code && session.jobId && session.segments.length > 0 && (
                <GlossaryPanel
                  key={code}
                  projectId={session.jobId}
                  sourceLang={
                    dubSourceLanguage(session.sourceLanguage, session.sourceLang) || 'auto'
                  }
                  targetLang={code}
                  segments={session.segments}
                  disabled={busy || Boolean(session.recovery)}
                  onCountChange={setGlossaryCount}
                  onClose={() => setGlossaryOpen(false)}
                />
              )}
              {selectedSegmentIds.size > 0 && (
                <DubBulkEditBar
                  busy={busy}
                  profiles={profiles}
                  selectedSegmentIds={selectedSegmentIds}
                  session={session}
                  setSelectedSegmentIds={setSelectedSegmentIds}
                  speakers={speakers}
                />
              )}
              {session.segments.length > 0 && (
                <div
                  ref={segmentList}
                  className="relative w-full"
                  style={{ height: segmentVirtualizer.getTotalSize() }}
                >
                  {!rowsReady && (
                    <div aria-hidden="true" className="space-y-2 p-3">
                      {[0, 1, 2, 3, 4].map((row) => (
                        <Skeleton key={row} className="h-20 w-full" />
                      ))}
                    </div>
                  )}
                  {rowsReady &&
                    segmentVirtualizer.getVirtualItems().map((row) => {
                      const index = row.index;
                      const segment = session.segments[index];
                      if (!segment) return null;
                      return (
                        <div
                          key={`${view}:${row.key}`}
                          ref={segmentVirtualizer.measureElement}
                          data-index={row.index}
                          className="absolute top-0 left-0 w-full [contain:layout_style] [will-change:transform]"
                          style={{
                            transform: `translate3d(0, ${row.start - segmentScrollMargin}px, 0)`,
                          }}
                        >
                          {view === 'timeline' ? (
                            <DubTimingRow
                              busy={busy}
                              code={code}
                              peaks={wave.peaks}
                              mediaDuration={mediaDuration}
                              find={find}
                              index={index}
                              issueSeverities={issueSeverities}
                              playbackSource={playbackSource}
                              playbackRange={cueRangeForTrack(preview, segment)}
                              previewDubSegment={previewDubSegment}
                              previewingSegmentId={previewingSegmentId}
                              readySpeechIds={readySpeechIds}
                              seekToSegment={seekToSegment}
                              segment={segment}
                              selectedSegmentId={selectedSegmentId}
                              session={session}
                              setSelectedSegmentId={setSelectedSegmentId}
                              onEdit={(id) => {
                                setSelectedSegmentId(id);
                                setEditingSegmentId(id);
                                showView('list', id);
                              }}
                            />
                          ) : (
                            <DubTranscriptRow
                              busy={busy}
                              code={code}
                              compact={compact}
                              cursors={cursors}
                              editingSegmentId={editingSegmentId}
                              expandedSegmentId={expandedSegmentId}
                              find={find}

                              inspector={inspector}
                              issueSeverities={issueSeverities}
                              livePreview={livePreview}
                              livePreviewEnabled={livePreviewEnabled}
                              previewDubSegment={previewDubSegment}
                              previewingSegmentId={previewingSegmentId}
                              profiles={profiles}
                              readySpeechIds={readySpeechIds}
                              regenerationBlock={regenerationBlock}
                              seekToSegment={seekToSegment}
                              segmentVirtualizer={segmentVirtualizer}
                              selectTranscriptSegment={selectTranscriptSegment}
                              selectedSegmentId={selectedSegmentId}
                              selectedSegmentIds={selectedSegmentIds}
                              session={session}
                              setClipCue={setClipCue}
                              setEditingSegmentId={setEditingSegmentId}
                              setExpandedSegmentId={setExpandedSegmentId}
                              setSelectedSegmentId={setSelectedSegmentId}
                              setSelectedSegmentIds={setSelectedSegmentIds}
                              splitAtCursor={splitAtCursor}
                              generateTargets={generateTargets}
                              index={index}
                              segment={segment}
                            />
                          )}
                        </div>
                      );
                    })}
                </div>
              )}
            </div>
          </div>
        </div>
        {/* Translate floats over the list's bottom-right corner, above the action footer. */}
        {translate && session.segments.length > 0 && (
          <div
            data-slot="dub-translate-float"
            className="pointer-events-none absolute end-7 bottom-6 z-20 flex @min-[48rem]/script:end-11"
          >
            <div className="pointer-events-auto origin-bottom-right scale-110 rounded-lg bg-background shadow-lg ring-2 ring-primary/60 ring-offset-2 ring-offset-background rtl:origin-bottom-left">
              {translate}
            </div>
          </div>
        )}
      </div>
      {compact && inspector}
      {!actionsInSetup && actions}
    </section>
  );
}
