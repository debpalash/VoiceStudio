import { useState, type ReactElement } from 'react';
import { InfoIcon } from 'lucide-react';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';

/**
 * The setup panels are toolboxes: controls stay visible and each explanation
 * is one hover, focus or tap away instead of a paragraph. Tooltips open on
 * hover only for a mouse, so a touch tap opens this one too.
 */
export function DubTip({
  text,
  children,
  openOnClick = false,
}: {
  text: string;
  children: ReactElement;
  /** For an info button: any click shows the explanation. It only opens, never
   *  toggles: a touch tap already opened it, and blur or an outside tap closes it. */
  openOnClick?: boolean;
}) {
  const [open, setOpen] = useState(false);
  return (
    <Tooltip open={open} onOpenChange={setOpen}>
      <TooltipTrigger
        render={children}
        // Base UI closes on the click that follows a touch tap; keep it open.
        closeOnClick={false}
        onPointerUp={(event) => {
          if (event.pointerType === 'touch') setOpen(true);
        }}
        onClick={openOnClick ? () => setOpen(true) : undefined}
      />
      <TooltipContent surface="theme" side="top" className="max-w-64">
        {text}
      </TooltipContent>
    </Tooltip>
  );
}

/** An info button whose accessible name is the explanation itself. */
export function DubInfoTip({ text }: { text: string }) {
  return (
    <DubTip text={text} openOnClick>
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
