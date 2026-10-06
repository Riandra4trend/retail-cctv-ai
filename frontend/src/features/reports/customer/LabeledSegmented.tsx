/** SegmentedControl with a visible caption, laid out like a form field (for toolbars). */
import { SegmentedControl, type SegmentedOption } from '@/components/ui/Form';

export function LabeledSegmented<T extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: SegmentedOption<T>[];
  onChange: (value: T) => void;
}) {
  return (
    <div className="field">
      {/* The radiogroup carries the same accessible name; the caption is visual only. */}
      <span className="field__label" aria-hidden="true">
        {label}
      </span>
      <SegmentedControl label={label} value={value} options={options} onChange={onChange} />
    </div>
  );
}
