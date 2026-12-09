import { useState, type ReactNode } from 'react';
import { ChevronRightIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';

/**
 * A section's rarely changed options, folded under one "Advanced" row so the
 * choices made on every project stay in view. It starts open when one of its
 * options is already in use, so a setting in effect is never hidden. Each
 * opened project (`dubProjectKey`) decides that again: a pane stays mounted
 * across project switches, so the group must not keep the last one's state.
 */
export function DubMore({
  project,
  open,
  children,
}: {
  project: string;
  open?: boolean;
  children: ReactNode;
}) {
  return (
    <DubMoreGroup key={project} open={open}>
      {children}
    </DubMoreGroup>
  );
}

function DubMoreGroup({ open, children }: { open?: boolean; children: ReactNode }) {
  const { t } = useTranslation();
  // Decided once: changing an option inside must not fold or unfold the group.
  const [initial] = useState(Boolean(open));
  return (
    <details data-slot="dub-more" open={initial || undefined} className="group/more">
      <summary className="flex min-h-7 cursor-pointer list-none items-center gap-1.5 rounded-md text-xs font-medium text-muted-foreground outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring [&::-webkit-details-marker]:hidden">
        <ChevronRightIcon
          aria-hidden="true"
          className="size-3.5 transition-transform group-open/more:rotate-90 rtl:-scale-x-100"
        />
        {/* The inner span carries the colour: global styles outrank utilities here. */}
        <span className="text-xs font-medium text-muted-foreground">
          {t('dub.flow_source_tools')}
        </span>
      </summary>
      <div className="space-y-3 pt-2">{children}</div>
    </details>
  );
}
