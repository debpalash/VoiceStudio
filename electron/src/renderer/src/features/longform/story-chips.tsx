import {
  useLayoutEffect,
  useRef,
  useState,
  type ComponentProps,
  type ComponentType,
  type CSSProperties,
  type ReactNode,
} from 'react';
import { CheckIcon, InfoIcon } from 'lucide-react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/popover';
import { Button } from '@/components/ui/button';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { cn } from '@/lib/utils';

const supportsFieldSizing = () =>
  typeof CSS !== 'undefined' &&
  typeof CSS.supports === 'function' &&
  CSS.supports('field-sizing', 'content');

/**
 * A borderless textarea that grows with its text. Chromium (Electron) sizes it
 * natively via `field-sizing: content`; browsers serving the web UI without it
 * fall back to measuring scrollHeight, so the editor looks the same everywhere.
 */
export function AutoSizeTextarea({
  inputRef,
  className,
  value,
  backdrop,
  ...props
}: ComponentProps<'textarea'> & {
  /** Drawn behind the words with the same wrapping: the same text, with parts marked. */
  backdrop?: ReactNode;
  inputRef?: (node: HTMLTextAreaElement | null) => void;
}) {
  const local = useRef<HTMLTextAreaElement | null>(null);
  useLayoutEffect(() => {
    const node = local.current;
    if (!node || supportsFieldSizing()) return;
    const fit = () => {
      node.style.height = 'auto';
      node.style.height = `${node.scrollHeight}px`;
    };
    fit();
    if (typeof ResizeObserver === 'undefined') return;
    let width = node.clientWidth;
    const observer = new ResizeObserver(() => {
      if (node.clientWidth === width) return;
      width = node.clientWidth;
      fit();
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, [value]);
  const box = cn('block w-full', className);
  const field = (
    <textarea
      dir="auto"
      ref={(node) => {
        local.current = node;
        inputRef?.(node);
      }}
      rows={1}
      value={value}
      className={cn(
        box,
        'relative resize-none overflow-hidden bg-transparent outline-none field-sizing-content placeholder:text-muted-foreground/70',
      )}
      {...props}
    />
  );
  // Always wrapped, so the field keeps its focus and caret when a mark comes or goes.
  return (
    <div className="relative">
      {backdrop && (
        <div
          aria-hidden="true"
          dir="auto"
          className={cn(
            box,
            'pointer-events-none absolute inset-0 overflow-hidden whitespace-pre-wrap break-words text-transparent select-none',
          )}
        >
          {backdrop}
        </div>
      )}
      {field}
    </div>
  );
}

const chipTone = {
  default: 'bg-muted/60 text-foreground/90 hover:bg-muted',
  muted: 'text-muted-foreground hover:bg-muted/60 hover:text-foreground',
  accent: 'bg-primary/12 text-primary hover:bg-primary/18',
} as const;

/** A small pill under a script line that opens its editor in a popover. */
export function ChipPopover({
  label,
  icon: Icon,
  tone = 'default',
  disabled,
  className,
  style,
  contentClassName,
  children,
  content,
  onOpenChange,
}: {
  label: string;
  icon: ComponentType<{ className?: string; 'aria-hidden'?: boolean | 'true' }>;
  tone?: keyof typeof chipTone;
  disabled?: boolean;
  className?: string;
  style?: CSSProperties;
  contentClassName?: string;
  children?: ReactNode;
  content: (close: () => void) => ReactNode;
  onOpenChange?: (open: boolean) => void;
}) {
  const [open, setOpenState] = useState(false);
  const setOpen = (next: boolean) => {
    setOpenState(next);
    onOpenChange?.(next);
  };
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger
        disabled={disabled}
        aria-label={label}
        title={label}
        style={style}
        className={cn(
          'inline-flex h-6 min-w-0 max-w-48 items-center gap-1 rounded-md px-1.5 text-xs outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-50 data-popup-open:bg-secondary data-popup-open:text-foreground',
          chipTone[tone],
          className,
        )}
      >
        <Icon className="size-3.5 shrink-0" aria-hidden="true" />
        {children !== undefined && <span className="truncate">{children}</span>}
      </PopoverTrigger>
      <PopoverContent
        className={cn('w-64 space-y-2 border border-foreground/15! p-2', contentClassName)}
      >
        {content(() => setOpen(false))}
      </PopoverContent>
    </Popover>
  );
}

/** A single-choice list inside a chip popover (who speaks, which voice). */
export function ChoiceList<T extends string | null>({
  label,
  options,
  value,
  disabled,
  onSelect,
}: {
  label: string;
  options: { id: T; name: string }[];
  value: T;
  disabled?: boolean;
  onSelect: (id: T) => void;
}) {
  return (
    <div role="group" aria-label={label} className="max-h-56 space-y-0.5 overflow-y-auto">
      {options.map((option) => {
        const selected = option.id === value;
        return (
          <Button
            key={option.id ?? ''}
            size="sm"
            variant={selected ? 'secondary' : 'ghost'}
            aria-pressed={selected}
            className="w-full justify-between font-normal"
            disabled={disabled}
            onClick={() => onSelect(option.id)}
          >
            <span className="truncate">{option.name}</span>
            {selected && <CheckIcon className="text-primary" aria-hidden="true" />}
          </Button>
        );
      })}
    </div>
  );
}

/** An icon-only button that names itself in a tooltip (and to screen readers). */
export function IconAction({
  label,
  icon: Icon,
  disabled,
  onClick,
  hint,
  description,
  size = 'icon-xs',
  variant = 'ghost',
  className,
}: {
  label: string;
  icon: ComponentType;
  disabled?: boolean;
  onClick: () => void;
  hint?: string;
  /** Longer tooltip text; the label stays the accessible name. */
  description?: string;
  size?: 'icon-xs' | 'icon-sm' | 'icon';
  variant?: 'ghost' | 'outline' | 'secondary';
  className?: string;
}) {
  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <Button
            size={size}
            variant={variant}
            aria-label={label}
            disabled={disabled}
            onClick={onClick}
            // Disabled actions stay focusable so their tooltip still names them.
            focusableWhenDisabled
            className={cn('aria-disabled:opacity-50', className)}
          />
        }
      >
        <Icon />
      </TooltipTrigger>
      <TooltipContent surface="theme" side="top">
        {hint ?? description ?? label}
      </TooltipContent>
    </Tooltip>
  );
}

/** A small (i) that explains a control in a tooltip instead of a paragraph of help text. */
export function InfoTip({ text }: { text: string }) {
  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <button
            type="button"
            aria-label={text}
            className="inline-flex size-6 items-center justify-center rounded-md text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
          />
        }
      >
        <InfoIcon className="size-3.5" aria-hidden="true" />
      </TooltipTrigger>
      <TooltipContent surface="theme" side="top" className="max-w-72">
        {text}
      </TooltipContent>
    </Tooltip>
  );
}
