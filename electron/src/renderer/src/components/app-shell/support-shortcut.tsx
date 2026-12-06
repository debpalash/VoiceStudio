import { Link } from '@tanstack/react-router';
import { useTranslation } from 'react-i18next';
import { Tooltip, TooltipTrigger, TooltipContent } from '@/components/ui/tooltip';
import './support-shortcut.css';
import { cn } from '@/lib/utils';
import { VoiceStudioProIcon } from '@/components/brand-icons';
import { GithubStar } from './github-star';
import { useAccount } from '@/features/account/use-account';
import { isProPlan } from '@/features/account/account-format';
import { getBridge } from '@/components/bridge';
import { runRendererTask } from '@/lib/global-error-recovery';

const CLASSES =
  'support-shortcut app-no-drag flex items-center gap-1.5 px-1.5 focus-visible:outline-2 focus-visible:outline-ring';

export function SupportShortcut({
  labelClassName,
}: {
  /** Lets a narrow header drop the visible word; the link keeps its full name. */
  labelClassName?: string;
}) {
  const { t } = useTranslation();
  const { state } = useAccount();
  // Two states: a Pro account sees "Get Pro app" (dashboard download page, the
  // open-source app and VoiceStudio Pro being different builds, #4284); everyone
  // else, signed in or not, sees "Get Pro" (plans page).
  const signedIn = !!(state?.available && state.accountEnabled && state.signedIn);
  const proDownload = signedIn && isProPlan(state?.plan) ? state?.links?.proDownload : undefined;
  const label = t(proDownload ? 'supportPlans.get_pro_app' : 'supportPlans.get_pro');
  return (
    <div className="flex shrink-0 items-center gap-0.5">
      <Tooltip>
        <TooltipTrigger
          render={
            proDownload ? (
              <button
                type="button"
                aria-label={label}
                className={CLASSES}
                onClick={() =>
                  runRendererTask('Open Pro download page', () =>
                    getBridge()?.files.openExternal(proDownload),
                  )
                }
              />
            ) : (
              <Link to="/pro" aria-label={label} className={CLASSES} />
            )
          }
        >
          <VoiceStudioProIcon aria-hidden="true" className="size-4 shrink-0" />
          {/* The mark and the word; the full name is the link's name and its tooltip. */}
          <span className={cn('hidden text-xs font-medium sm:inline', labelClassName)}>
            {t('supportPlans.pro')}
          </span>
        </TooltipTrigger>
        <TooltipContent surface="theme" side="bottom">
          {label}
        </TooltipContent>
      </Tooltip>
      <GithubStar />
    </div>
  );
}
