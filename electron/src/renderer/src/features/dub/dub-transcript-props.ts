import type { Dispatch, ReactNode, RefObject, SetStateAction } from 'react';
import type { UseQueryResult } from '@tanstack/react-query';
import type { Virtualizer as ReactVirtualizer } from '@tanstack/react-virtual';
import type { MultiLanguageTarget } from '@shared/utils/multiLang';
import type { Profile } from '@/lib/api/types';
import type { CatalogueModel } from '@/features/settings/model-catalogue-query';
import type { TranslationEngine } from '@/features/settings/translation-settings';
import type { CheckpointStage } from './checkpoint-banner';
import type { DubGuideStep } from './dub-project-guide';
import type { DubInputOptions } from './dub-input-selection';
import type { CueBounds } from './dub-cue-playback';
import type { DubSegment, DubSession } from './dub-session';
import type { TextMatch } from './segment-find';
import type { DubGenerationOptions } from './dub-generation-request';

export interface DubTranscriptProps {
  actions: ReactNode;
  actionsInSetup: boolean;
  activeTranslationProgress: { ready: number; total: number };
  batchTargets: MultiLanguageTarget[];
  batchTranslationBlock: string | undefined;
  busy: boolean;
  canRestoreOriginal: boolean;
  canSeekTrack: (track: string) => boolean;
  cancelling: boolean;
  capturePreviewPosition: (stopAudition?: boolean) => void;
  checkpoint: { stage: CheckpointStage; id: string } | null;
  clearAuditions: () => void;
  code: string | undefined;
  compact: boolean;
  cueRangeForTrack: (track: string, cue: DubSegment[][number] | undefined) => CueBounds | undefined;
  cursors: RefObject<Map<string, number>>;
  demoDismissed: boolean;
  editHistory: { undoDepth: number; redoDepth: number };
  editingSegmentId: string | null;
  errorMessage: string | null | undefined;
  executeGeneration: (regenOnly?: string[]) => Promise<void>;
  expandedSegmentId: string | null;
  failedSpeechRow: number;
  failedSpeechSegmentId: unknown;
  failedTranslationCount: number;
  find: {
    query: string;
    activeRange: (
      id: string,
      field: TextMatch['field'],
    ) =>
      | { activeStart: number; activeEnd: number }
      | { activeStart: undefined; activeEnd: undefined };
    holdsActive: (id: string, field: TextMatch['field']) => boolean;
    bar: {
      query: string;
      replacement: string;
      matchIndex: number;
      matchCount: number;
      canReplace: boolean;
      canReplaceAll: boolean;
      onQuery: (value: string) => void;
      onReplacement: Dispatch<SetStateAction<string>>;
      onPrev: () => void;
      onNext: () => void;
      onReplace: () => void;
      onReplaceAll: () => void;
    };
  };
  generateTargets: (regenOnly?: string[]) => void;
  generationReview: {
    options: DubGenerationOptions;
    segments?: DubSegment[] | undefined;
    effectiveTts?: string | undefined;
  } | null;
  glossaryLabel: string;
  glossaryOpen: boolean;
  guide: {
    completed: boolean[];
    textReady: boolean;
    voiceReady: boolean;
    scriptReady: boolean;
    audioReady: boolean;
    allComplete: boolean;
    next: number;
    nextStep: DubGuideStep;
    running: boolean;
  };
  hasMonitor: boolean;
  input: RefObject<HTMLInputElement | null>;
  inspector: ReactNode;
  installedAsrModel: CatalogueModel | undefined;
  issueSeverities: Map<string, 'error' | 'warning'>;
  job: string;
  landing: boolean;
  livePreview: {
    liveSegmentId: string | null;
    onEdit: (segment: DubSegment, text: string) => void;
    onToggle: (segment: DubSegment) => void;
    stop: () => void;
  };
  livePreviewEnabled: boolean;
  localSource: { name: string; size: number; url?: string | undefined } | null;
  mainScroll: RefObject<HTMLDivElement | null>;
  mainScrollContent: RefObject<HTMLDivElement | null>;
  narrationPending: boolean;
  openCueOptions: (id: string) => void;
  pasteTranslationOpen: boolean;
  pendingCueRange: RefObject<{ cueId: string; track: string; seekId: number } | null>;
  playbackSource: string;
  preview: string;
  previewDubSegment: (segment: DubSegment[][number]) => Promise<void>;
  previewPlayer: RefObject<HTMLMediaElement | null>;
  previewTracks: string[];
  previewingSegmentId: string | null;
  profiles: UseQueryResult<Profile[]>;
  provider: TranslationEngine | undefined;
  qcRunning: boolean;
  readinessMessage: string | undefined;
  readySpeechIds: Set<string>;
  recoverWithInstalledAsr: () => Promise<void>;
  recoveringAsr: boolean;
  regenerationBlock: string | undefined;
  retryTranslationReady: boolean;
  reviewOptions: DubGenerationOptions | null | undefined;
  sampleDownloadAbort: RefObject<AbortController | null>;
  seekToSegment: (segment: DubSegment[][number]) => void;
  segmentList: RefObject<HTMLDivElement | null>;
  segmentPreview: { jobId: string; id: string; url: string } | null;
  segmentScrollMargin: number;
  segmentVirtualizer: ReactVirtualizer<HTMLDivElement, Element>;
  selectTranscriptSegment: (id: string, seek?: boolean) => void;
  selectedSegmentId: string | null;
  selectedSegmentIds: Set<string>;
  session: DubSession;
  setClipCue: Dispatch<SetStateAction<{ job: string; language: string; id: string } | undefined>>;
  setDemoDismissed: Dispatch<SetStateAction<boolean>>;
  setDismissedCheckpoints: Dispatch<SetStateAction<Set<string>>>;
  setEditingSegmentId: Dispatch<SetStateAction<string | null>>;
  setExpandedSegmentId: Dispatch<SetStateAction<string | null>>;
  setGenerationReview: Dispatch<
    SetStateAction<{
      options: DubGenerationOptions;
      segments?: DubSegment[] | undefined;
      effectiveTts?: string | undefined;
    } | null>
  >;
  setGlossaryCount: Dispatch<SetStateAction<number>>;
  setGlossaryOpen: Dispatch<SetStateAction<boolean>>;
  setLivePreviewEnabled: Dispatch<SetStateAction<boolean>>;
  setPasteTranslationOpen: Dispatch<SetStateAction<boolean>>;
  setPreview: (track: string) => void;
  setSegmentPreview: Dispatch<SetStateAction<{ jobId: string; id: string; url: string } | null>>;
  setSelectedSegmentId: Dispatch<SetStateAction<string | null>>;
  setSelectedSegmentIds: Dispatch<SetStateAction<Set<string>>>;
  source: string;
  sourcePanel: ReactNode;
  speakers: string[];
  splitAtCursor: (id: string, text: string) => void;
  stage: string;
  startUpload: (
    file: File,
    subtitles?: File,
    profileId?: string,
    options?: DubInputOptions,
  ) => false | Promise<boolean>;
  target: string;
  translateTargets: (forceAgent?: boolean) => Promise<void>;
  translationReady: boolean;
  ttsBlocker: 'engine' | 'loading' | null;
  verificationPublication: string | undefined;
  verifyDub: () => Promise<void>;
  workflow: ReactNode;
}
