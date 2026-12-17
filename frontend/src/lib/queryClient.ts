import { QueryClient } from '@tanstack/react-query';

export const queryClient = new QueryClient();

/** Refetch everything a confirmed, rejected or undone change can affect (keys match by prefix). */
export function invalidateAfterChange(): Promise<unknown> {
  const keys = ['datasources', 'schema', 'history', 'versions', 'saved', 'report', 'work-session', 'preview'];
  return Promise.all(keys.map((k) => queryClient.invalidateQueries({ queryKey: [k] })));
}
