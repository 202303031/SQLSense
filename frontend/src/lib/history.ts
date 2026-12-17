/** Labels and colours for audit-log entries, shared by the user's and the admin's history views. */
export const ACTIONS: Record<string, string> = {
  nl_query: 'Question', sql_read: 'SQL read', preview: 'Preview', execute: 'Change', reject: 'Rejected', undo: 'Undo',
  upload: 'Upload', request_approval: 'Approval requested', approve: 'Approved', reject_approval: 'Approval rejected',
  set_role: 'Role changed', protect_column: 'Column protected', unprotect_column: 'Column unprotected',
};

export const STATUSES = ['executed', 'previewed', 'pending', 'approved', 'failed', 'rolled_back', 'rejected', 'stale'];

export const STATUS_CLS: Record<string, string> = {
  executed: 'text-accent-cyan', failed: 'text-semantic-error', rolled_back: 'text-semantic-error',
  rejected: 'text-primary-muted', previewed: 'text-primary-muted', confirmed: 'text-semantic-amber',
  pending: 'text-semantic-amber', approved: 'text-accent-cyan', stale: 'text-semantic-error',
};
