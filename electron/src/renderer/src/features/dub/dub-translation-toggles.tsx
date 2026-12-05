import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import { Switch } from '@/components/ui/switch';
import type { TranslationEngine } from '@/features/settings/translation-settings';
import { setDubTranslationOptions, type DubSession } from './dub-session';
import { DubInfoTip } from './dub-info-tip';

type ToggleKey = 'autoGlossary' | 'reflectPass' | 'condenseSuggest';
interface ToggleRow {
  key: ToggleKey;
  label: string;
  help: string;
  fallback: boolean;
}

const LLM_ROWS: ToggleRow[] = [
  {
    key: 'autoGlossary',
    label: 'dub.auto_glossary_label',
    help: 'dub.auto_glossary_title',
    fallback: true,
  },
  { key: 'reflectPass', label: 'dub.reflect_label', help: 'dub.reflect_title', fallback: true },
];
const CONDENSE: ToggleRow = {
  key: 'condenseSuggest',
  label: 'dub.condense_label',
  help: 'dub.condense_title',
  fallback: false,
};

/** Engine translation refinements: one compact switch row each, help in its info tip. */
export function DubTranslationToggles({
  session,
  locked,
  provider,
}: {
  session: DubSession;
  locked: boolean;
  provider?: TranslationEngine;
}) {
  const { t } = useTranslation();
  const id = useId();
  const rows = provider?.id === 'openai' ? [...LLM_ROWS, CONDENSE] : [CONDENSE];
  return (
    <div className="space-y-1.5 pt-1">
      {rows.map((row) => (
        // The info button stays outside the label, so a click on the text
        // still toggles the switch and the switch keeps its name.
        <div key={row.key} className="flex items-center gap-1.5 text-xs">
          <label htmlFor={`${id}-${row.key}`} className="min-w-0 truncate font-medium">
            {t(row.label)}
          </label>
          <DubInfoTip text={t(row.help)} />
          <Switch
            id={`${id}-${row.key}`}
            className="ml-auto"
            checked={session[row.key] ?? row.fallback}
            disabled={locked}
            onCheckedChange={(checked) => setDubTranslationOptions({ [row.key]: checked })}
          />
        </div>
      ))}
    </div>
  );
}
