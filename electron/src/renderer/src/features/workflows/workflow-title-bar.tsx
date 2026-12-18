import { Menu } from '@base-ui/react/menu';
import { useTranslation } from 'react-i18next';
import { CheckIcon, CircleAlertIcon, CopyIcon, EllipsisIcon, PlayIcon, Trash2Icon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import type { StepSetupIssue, WorkflowStep } from './workflow-model';

/** Inline-editable workflow name, autosave status and the workflow's actions. */
export function WorkflowTitleBar({
  name,
  running,
  saved,
  blocked,
  canDelete,
  onRename,
  onRestoreName,
  onSetUp,
  onRun,
  onDuplicate,
  onDelete,
}: {
  name: string;
  running: boolean;
  saved: boolean;
  /** The first step that still needs setup, which keeps Run unavailable. */
  blocked: { step: WorkflowStep; issue: StepSetupIssue } | null;
  canDelete: boolean;
  onRename(name: string): void;
  onRestoreName(): void;
  onSetUp(step: WorkflowStep): void;
  onRun(): void;
  onDuplicate(): void;
  onDelete(): void;
}) {
  const { t } = useTranslation();
  const actions = [
    { label: t('workflows.duplicate'), icon: CopyIcon, disabled: running, run: onDuplicate },
    { label: t('workflows.delete'), icon: Trash2Icon, disabled: running || !canDelete, run: onDelete },
  ];
  return (
    <div className="workflow-intro">
      <div className="workflow-intro__title">
        <div className="workflow-title-row">
          <input
            className="workflow-title-input"
            aria-label={t('workflows.name_label')}
            value={name}
            disabled={running}
            maxLength={120}
            onChange={(event) => onRename(event.target.value)}
            onBlur={() => {
              if (!name.trim()) onRestoreName();
            }}
          />
          {saved && (
            <span className="workflow-saved" title={t('workflows.saved_hint')}>
              <CheckIcon size={12} aria-hidden="true" />
              {t('workflows.saved')}
            </span>
          )}
        </div>
        <p>{t('workflows.subtitle')}</p>
      </div>
      <div className="workflow-intro__actions">
        {blocked && (
          <button
            type="button"
            id="workflow-run-blocked"
            className="workflow-run-blocked"
            disabled={running}
            title={t(`workflowRun.invalid_${blocked.issue}`)}
            onClick={() => onSetUp(blocked.step)}
          >
            <CircleAlertIcon size={13} aria-hidden="true" />
            {t('workflows.run_blocked', {
              step: blocked.step.title || t(`workflows.step_${blocked.step.kind}`),
            })}
          </button>
        )}
        <Button
          size="sm"
          disabled={Boolean(blocked)}
          aria-describedby={blocked ? 'workflow-run-blocked' : undefined}
          onClick={onRun}
        >
          <PlayIcon size={15} aria-hidden="true" />
          {t('workflowRun.run')}
        </Button>
        {actions.map(({ label, icon: Icon, disabled, run }) => (
          <Button key={label} className="hidden @min-[36rem]:inline-flex" size="sm"
            variant="outline" disabled={disabled} onClick={run}>
            <Icon size={15} aria-hidden="true" />
            {label}
          </Button>
        ))}
        <Menu.Root>
          <Menu.Trigger
            render={<Button size="icon-sm" variant="outline" className="@min-[36rem]:hidden" />}
            disabled={running}
            aria-label={t('workflows.title') + ' · ' + t('gallery.more_actions')}
            title={t('gallery.more_actions')}
          >
            <EllipsisIcon aria-hidden="true" />
          </Menu.Trigger>
          <Menu.Portal>
            <Menu.Positioner align="end" sideOffset={4} className="z-50">
              <Menu.Popup className="min-w-40 rounded-lg border bg-popover p-1 text-popover-foreground shadow-lg">
                {actions.map(({ label, icon: Icon, disabled, run }) => (
                  <Menu.Item
                    key={label}
                    className="flex items-center gap-2 rounded-md px-3 py-2 text-sm outline-none data-highlighted:bg-accent data-disabled:opacity-50"
                    disabled={disabled}
                    onClick={run}
                  >
                    <Icon size={15} aria-hidden="true" />
                    {label}
                  </Menu.Item>
                ))}
              </Menu.Popup>
            </Menu.Positioner>
          </Menu.Portal>
        </Menu.Root>
      </div>
    </div>
  );
}
