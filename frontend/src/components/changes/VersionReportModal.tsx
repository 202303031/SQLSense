import { useQuery } from '@tanstack/react-query';
import { api, errorMessage } from '../../api/client';
import { runSql } from '../../lib/runners';
import Modal from '../Modal';
import ChangeReportView from './ChangeReportView';

interface Props {
  versionId: string;
  datasourceId: string;
  onClose: () => void;
}

export default function VersionReportModal({ versionId, datasourceId, onClose }: Props) {
  const { data, isLoading, error } = useQuery({ queryKey: ['report', versionId], queryFn: () => api.versions.report(versionId) });
  return (
    <Modal wide onClose={onClose}
           title={data ? `${data.version.table} · version ${data.version.version} (${data.version.action})` : 'Change report'}>
      {isLoading && <div className="text-sm text-primary-muted animate-pulse">Comparing with the previous version…</div>}
      {error && <div className="text-sm text-semantic-error">{errorMessage(error)}</div>}
      {data && (
        <ChangeReportView report={data} onRunSql={(sql) => { runSql(datasourceId, sql); onClose(); }} />
      )}
    </Modal>
  );
}
