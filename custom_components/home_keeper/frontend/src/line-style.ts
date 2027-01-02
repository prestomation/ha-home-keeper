/** How a buy task is titled on a to-do list. The backend has the same values
 *  (`shopping.LINE_STYLES`). */
export const LINE_STYLES = ['with_verb', 'product_only'] as const;
export type LineStyle = (typeof LINE_STYLES)[number];

/** Anything unknown reads as the default, like `shopping.normalize_line_style`. */
export function normalizeLineStyle(value: unknown): LineStyle {
  return value === 'product_only' ? 'product_only' : 'with_verb';
}
