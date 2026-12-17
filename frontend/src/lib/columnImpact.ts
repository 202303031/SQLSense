import type { ColumnImpact } from '../api/types';

/** What happens to a column, in words. */
export function describeImpact(c: ColumnImpact): string {
  switch (c.action) {
    case 'update': return c.expression ? `set to ${c.expression}` : 'updated';
    case 'insert': return 'filled in new rows';
    case 'delete': return 'values deleted with their rows';
    case 'drop': return 'dropped';
    case 'add': return c.new_type ? `added (${c.new_type})` : 'added';
    case 'rename': return `renamed to ${c.new_name ?? '?'}`;
    case 'retype': return `type changed to ${c.new_type ?? '?'}`;
    case 'alter': return 'definition changed';
    case 'merge': return 'merged';
    default: return c.action;
  }
}
