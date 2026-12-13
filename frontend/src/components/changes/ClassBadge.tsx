const STYLE: Record<string, string> = {
  READ: 'text-accent-cyan border-accent-cyan/30',
  WRITE: 'text-semantic-amber border-semantic-amber/30',
  DDL: 'text-semantic-amber border-semantic-amber/30',
  DANGEROUS: 'text-semantic-error border-semantic-error/40',
  REJECTED: 'text-semantic-error border-semantic-error/40',
};

export default function ClassBadge({ value }: { value: string | null | undefined }) {
  if (!value) return null;
  return (
    <span className={`text-[10px] font-mono font-semibold uppercase tracking-wider border rounded px-1.5 py-0.5 ${
      STYLE[value] ?? 'text-primary-muted border-slate-hairline'}`}>
      {value}
    </span>
  );
}
