let counter = 0;

/** Stable React keys for editable list rows (never sent to the API). */
export function localKey(prefix = 'row'): string {
  counter += 1;
  return `${prefix}-${counter}`;
}
