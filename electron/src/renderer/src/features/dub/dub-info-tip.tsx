import type { ReactElement } from 'react';
import { InfoIcon } from 'lucide-react';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';

/**
 * The setup panels are toolboxes: controls stay visible and each explanation
 * is one hover or focus away instead of a paragraph.
 */
export function DubTip({ text, children }: { text: string; children: ReactElement }) {
  return (
    <Tooltip>
      <TooltipTrigger render={children} />
      <TooltipContent surface="theme" side="top" className="max-w-64">
        {text}
      </TooltipContent>
    </Tooltip>
  );
}

/** An info button whose accessible name is the explanation itself. */
export function DubInfoTip({ text }: { text: string }) {
  return (
    <DubTip text={text}>
      <button
        type="button"
        aria-label={text}
        // Inside a <summary> a click would toggle the section.
        onClick={(event) => event.preventDefault()}
        className="inline-grid size-4 shrink-0 place-items-center rounded-sm text-muted-foreground outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
      >
        <InfoIcon aria-hidden="true" className="size-3.5" />
      </button>
    </DubTip>
  );
}
