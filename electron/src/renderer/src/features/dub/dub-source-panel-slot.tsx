import { clearDubInputFiles } from './dub-input-selection';
import { DubSourcePanel } from './dub-source-panel';
import { importDubSubtitles, ingestDubUrl, isDubUrl } from './dub-session';
import type { DubPageModel } from './use-dub-page-model';

export function DubSourcePanelSlot({ model }: { model: DubPageModel }) {
  const {
    session,
    cancelling,
    editHistory,
    input,
    sourceGuide,
    localSource,
    modelCatalogue,
    busy,
    setPreview,
    diarisationReady,
    sourceRemovable,
    startUpload,
    removeVideo,
  } = model;
  return (
    <div ref={sourceGuide}>
      <DubSourcePanel
        session={session}
        busy={busy}
        cancelling={cancelling}
        inputRef={input}
        localSize={localSource?.name === session.filename ? localSource.size : undefined}
        removable={sourceRemovable}
        confirmRemove={Boolean(
          session.recovery || session.segments.length > 0 || editHistory.undoDepth > 0,
        )}
        diarisationReady={modelCatalogue.isSuccess ? diarisationReady : undefined}
        onFile={startUpload}
        onUrl={(link, cookieFile, fetchSubs) => {
          if (busy || cancelling || session.recovery || !isDubUrl(link)) return;
          setPreview('original');
          void ingestDubUrl(link, cookieFile, fetchSubs);
          clearDubInputFiles();
        }}
        onSubtitles={(file, profileId, options) => {
          setPreview('original');
          return importDubSubtitles(file, profileId, options);
        }}
        onRemove={() => void removeVideo()}
      />
    </div>
  );
}
