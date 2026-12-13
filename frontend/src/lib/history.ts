/** Labels and colours for audit-log entries, shared by the user's and the admin's history views. */
export const ACTIONS: Record<string, string> = {
  nl_query: 'Question', sql_read: 'SQL read', preview: 'Preview', execute: 'Change', reject: 'Rejected', undo: 'Undo',
  upload: 'Upload',
};

export const STATUSES = ['executed', 'previewed', 'failed', 'rolled_back', 'rejected'];

export const STATUS_CLS: Record<string, string> = {
  executed: 'text-accent-cyan', failed: 'text-semantic-error', rolled_back: 'text-semantic-error',
  rejected: 'text-primary-muted', previewed: 'text-primary-muted', confirmed: 'text-semantic-amber',
};
