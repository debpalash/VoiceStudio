import type { ComponentType, ReactNode } from 'react';

/**
 * A docked panel's header: its icon and name, styled like Preview's, and the
 * handle the panel is dragged by.
 */
export function DubPanelHeader({
  icon: Icon,
  title,
  children,
}: {
  icon: ComponentType<{ className?: string }>;
  title: string;
  children?: ReactNode;
}) {
  return (
    <header
      data-dock-handle=""
      className="flex min-h-10 shrink-0 items-center gap-2 border-b border-border/50 bg-card/35 px-3 py-1"
    >
      <h2 className="me-auto flex min-w-0 items-center gap-2 truncate text-sm font-semibold">
        <Icon className="size-4 shrink-0 text-primary" />
        <span className="truncate" title={title}>
          {title}
        </span>
      </h2>
      {children}
    </header>
  );
}
