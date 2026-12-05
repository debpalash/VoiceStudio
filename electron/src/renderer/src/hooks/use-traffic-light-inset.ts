import { useLayoutEffect, useRef, useState } from 'react';
import {
  MAC_TRAFFIC_LIGHTS,
  MAC_TRAFFIC_LIGHTS_HEIGHT,
  MAC_TRAFFIC_LIGHTS_INLINE_END,
} from '@shared/utils/windowChrome';
import { isMac } from '@/components/bridge';
import { useWindowFullscreen } from '@/hooks/use-window-fullscreen';

/**
 * How far a titlebar row must inset its content to clear the macOS traffic
 * lights. Measured, not assumed: the lights reach past the slim rail into a
 * column beside it, but never into one further right, nor into a row that sits
 * below them (a side pane under the page's title bar).
 */
export function useTrafficLightInset<Row extends HTMLElement = HTMLDivElement>(enabled: boolean) {
  const ref = useRef<Row>(null);
  const [inset, setInset] = useState(0);
  useLayoutEffect(() => {
    const row = ref.current;
    if (!enabled || !row) return setInset(0);
    const measure = () => {
      const { left, top } = row.getBoundingClientRect();
      const below = top >= MAC_TRAFFIC_LIGHTS.y + MAC_TRAFFIC_LIGHTS_HEIGHT;
      setInset(below ? 0 : Math.max(0, Math.ceil(MAC_TRAFFIC_LIGHTS_INLINE_END - left)));
    };
    measure();
    // The row moves when a column before it resizes (rail collapse, pane drag),
    // however deep the row sits inside its own column.
    const observer = new ResizeObserver(measure);
    for (let box: Element | null = row; box && box !== document.body; box = box.parentElement) {
      for (let node = box.previousElementSibling; node; node = node.previousElementSibling) {
        observer.observe(node);
      }
    }
    observer.observe(row);
    window.addEventListener('resize', measure);
    return () => {
      observer.disconnect();
      window.removeEventListener('resize', measure);
    };
  }, [enabled]);
  return [ref, inset] as const;
}

/** Ref and style for a page's title row, so its title never crowds the traffic lights. */
export function usePageTitleInset() {
  const fullscreen = useWindowFullscreen();
  const [ref, inset] = useTrafficLightInset<HTMLElement>(isMac() && !fullscreen);
  // Extra air past the lights, so the title does not read as part of them.
  // The lights stay on the physical left, also in right-to-left languages.
  return { ref, style: inset ? { paddingLeft: inset + 20 } : undefined };
}
