import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import { Label } from '@/components/ui/label';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import type { UseRecording } from '@/hooks/use-recording';
import { pickableInputs } from '@/lib/audio/recorder';
const DEFAULT_INPUT = '__default__';
export function RecordingInputs({
  rec,
  disabled = false,
  allowSystemAudio = true,
}: {
  rec: UseRecording;
  disabled?: boolean;
  allowSystemAudio?: boolean;
}) {
  const { t } = useTranslation();
  const busy = disabled || rec.isStarting || rec.isRecording;
  const sourceId = useId();
  const deviceId = useId();
  const channelsId = useId();
  const showSourceSelector = allowSystemAudio && rec.systemAudioSupported;
  const captureSource = allowSystemAudio ? (rec.captureSource ?? 'microphone') : 'microphone';
  const isSystemAudio = captureSource === 'system';

  const sourceItems = [
    { value: 'microphone', label: t('recording.source_microphone') },
    { value: 'system', label: t('recording.source_system') },
  ];
  const inputItems = [
    { value: DEFAULT_INPUT, label: t('recording.default_input') },
    ...pickableInputs(rec.inputs, rec.selectedInputId).map((d, i) => ({
      value: d.deviceId,
      label: d.label || t('recording.microphone_number', { number: i + 1 }),
    })),
  ];
  const channelItems = (['auto', 'mono', 'stereo'] as const).map((value) => ({
    value,
    label: t(`recording.channels_${value}`),
  }));

  return (
    <div className="flex flex-col gap-3">
      {showSourceSelector ? (
        <div className="flex min-w-0 flex-col gap-1.5">
          <Label
            htmlFor={sourceId}
            className="text-[length:var(--text-label)] text-muted-foreground"
          >
            {t('recording.source')}
          </Label>
          <Select
            items={sourceItems}
            value={captureSource}
            onValueChange={(value) => {
              if (!busy && (value === 'microphone' || value === 'system')) {
                rec.setCaptureSource(value);
              }
            }}
            disabled={busy}
          >
            <SelectTrigger id={sourceId} className="w-full" size="sm">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {sourceItems.map((item) => (
                <SelectItem key={item.value} value={item.value}>
                  {item.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      ) : null}
      {isSystemAudio ? (
        <p className="text-[length:var(--text-caption)] text-muted-foreground">
          {t('recording.system_audio_hint')}
        </p>
      ) : (
        <div className="grid grid-cols-[minmax(0,2fr)_minmax(0,1fr)] gap-3 max-sm:grid-cols-1">
          <div className="flex min-w-0 flex-col gap-1.5">
            <Label
              htmlFor={deviceId}
              className="text-[length:var(--text-label)] text-muted-foreground"
            >
              {t('recording.input_device')}
            </Label>
            <Select
              items={inputItems}
              value={rec.selectedInputId || DEFAULT_INPUT}
              onValueChange={(value) => {
                if (!busy && typeof value === 'string') {
                  rec.setSelectedInputId(value === DEFAULT_INPUT ? '' : value);
                }
              }}
              disabled={busy}
            >
              <SelectTrigger id={deviceId} className="w-full" size="sm">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {inputItems.map((item) => (
                  <SelectItem key={item.value} value={item.value}>
                    {item.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="flex min-w-0 flex-col gap-1.5">
            <Label
              htmlFor={channelsId}
              className="text-[length:var(--text-label)] text-muted-foreground"
            >
              {t('recording.channels')}
            </Label>
            <Select
              items={channelItems}
              value={rec.channelMode}
              onValueChange={(value) => {
                if (!busy && (value === 'auto' || value === 'mono' || value === 'stereo')) {
                  rec.setChannelMode(value);
                }
              }}
              disabled={busy}
            >
              <SelectTrigger id={channelsId} className="w-full" size="sm">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {channelItems.map((item) => (
                  <SelectItem key={item.value} value={item.value}>
                    {item.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </div>
      )}
    </div>
  );
}
