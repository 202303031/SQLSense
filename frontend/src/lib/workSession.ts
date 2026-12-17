import { useQuery } from '@tanstack/react-query';
import { api } from '../api/client';

export const sessionKey = (datasourceId: string) => ['work-session', datasourceId];

/** The open edit session on a datasource, if any (shares the edit-session bar's query). */
export function useOpenSession(datasourceId: string | null) {
  return useQuery({
    queryKey: sessionKey(datasourceId ?? ''), enabled: !!datasourceId,
    queryFn: () => api.workSessions.current(datasourceId!),
  }).data ?? null;
}
