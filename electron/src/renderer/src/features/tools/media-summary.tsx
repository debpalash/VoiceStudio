import { useTranslation } from 'react-i18next';

type Stream = {
  codec_name?: string;
  codec_type?: string;
  sample_rate?: string;
  channels?: number;
  duration?: string;
};

export function MediaSummary({ data }: {
  data: { format?: { duration?: string; format_name?: string }; streams?: Stream[] };
}) {
  const { t, i18n } = useTranslation();
  const streams = data.streams ?? [];
  const audio = streams.find((stream) => stream.codec_type === 'audio');
  const seconds = Number(data.format?.duration ?? audio?.duration);
  const rate = Number(audio?.sample_rate);
  const number = new Intl.NumberFormat(i18n.language, { maximumFractionDigits: 3 });
  const fields = [
    [t('clone.duration'), Number.isFinite(seconds) ? number.format(seconds) : null],
    [t('exportModal.format'), data.format?.format_name],
    [t('tools.codec'), [...new Set(streams.map((s) => s.codec_name).filter(Boolean))].join(', ')],
    [t('tools.sample_rate'), rate > 0 ? t('cloneQuality.sampleRate', { rate: number.format(rate / 1000) }) : null],
    [t('recording.channels'), audio?.channels ? number.format(audio.channels) : null],
  ];
  return (
    <>
      <dl className="grid grid-cols-2 gap-4 text-sm">
        {fields.map(([label, value]) => value && (
          <div key={label} className="min-w-0">
            <dt className="text-muted-foreground">{label}</dt>
            <dd className="break-words font-medium tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
      <details>
        <summary className="cursor-pointer text-sm">{t('common.details')}</summary>
        <pre className="mt-2 overflow-auto whitespace-pre-wrap break-words text-xs">
          {JSON.stringify(data, null, 2)}
        </pre>
      </details>
    </>
  );
}
