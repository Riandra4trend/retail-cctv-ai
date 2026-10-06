/** Read-only, pretty-printed JSON with a copy button. */
import { useId, useMemo } from 'react';
import { CopyButton } from '@/components/misc';
import { prettyJson } from '../utils/audit';

export function JsonViewer({ value, label }: { value: unknown; label: string }) {
  const id = useId();
  const text = useMemo(() => prettyJson(value), [value]);
  return (
    <div className="stack-sm">
      <div className="row-between">
        <span id={id} className="field__label" style={{ margin: 0 }}>
          {label}
        </span>
        <span className="row gap-1">
          <CopyButton text={text} />
        </span>
      </div>
      {/* Focusable so keyboard users can scroll long payloads. */}
      <pre className="code-block admin-json" tabIndex={0} aria-labelledby={id}>
        {text}
      </pre>
    </div>
  );
}
