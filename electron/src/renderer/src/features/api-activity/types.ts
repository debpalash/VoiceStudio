export type ApiActivityStatus = 'running' | 'completed' | 'failed' | 'cancelled';
export type ApiActivityStage =
  | 'received'
  | 'queued'
  | 'loading_model'
  | 'generating'
  | 'encoding'
  | 'streaming'
  | 'completed'
  | 'failed'
  | 'cancelled';

/** Metadata only: the activity endpoint never returns request or audio content. */
export interface ApiActivityRequest {
  id: string;
  method: string;
  path: string;
  source: 'openai' | 'elevenlabs' | 'native';
  status: ApiActivityStatus;
  stage: ApiActivityStage;
  engine: string | null;
  model: string | null;
  started_at: number;
  finished_at: number | null;
  elapsed_ms: number;
  http_status: number | null;
  response_bytes: number;
  error_code: string | null;
}

export interface ApiActivitySnapshot {
  requests: ApiActivityRequest[];
  dropped: number;
  limit: number;
}
