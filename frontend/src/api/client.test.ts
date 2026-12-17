import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, api, errorMessage } from './client';
import { useAuthStore } from '../store/useAuthStore';
import { useWorkspaceStore } from '../store/useWorkspaceStore';

afterEach(() => vi.unstubAllGlobals());

function stubFetch(status: number, body: unknown) {
  const fetch = vi.fn(async () => new Response(JSON.stringify(body), { status }));
  vi.stubGlobal('fetch', fetch);
  return fetch;
}

describe('ApiError', () => {
  it('keeps the status and the server detail', async () => {
    stubFetch(410, { detail: 'The snapshot was pruned' });
    const err = await api.sql.undo('cr1').catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(410);
    expect(errorMessage(err)).toBe('The snapshot was pruned (no longer available)');
  });

  it('turns 429 into a plain explanation', async () => {
    stubFetch(429, { detail: 'Too many concurrent queries' });
    const err = await api.sql.run('SELECT 1').catch((e) => e);
    expect(err.status).toBe(429);
    expect(errorMessage(err)).toMatch(/Too many queries are running/);
  });

  it('joins validation errors (422 detail lists)', async () => {
    stubFetch(422, { detail: [{ msg: 'field required' }, { msg: 'too short' }] });
    const err = await api.savedQueries.create({ name: '', sql: '' }).catch((e) => e);
    expect(err.message).toBe('field required; too short');
  });
});

describe('requests', () => {
  it('send the same X-Session-Id on every request of a tab', async () => {
    const fetch = stubFetch(200, []);
    await api.datasources.list();
    await api.savedQueries.list('ds1');
    const ids = fetch.mock.calls.map((c) => ((c as unknown[])[1] as RequestInit).headers as Record<string, string>)
      .map((h) => h['X-Session-Id']);
    expect(ids[0]).toMatch(/^[0-9a-f-]{36}$/);
    expect(ids[1]).toBe(ids[0]);
    expect((fetch.mock.calls[1] as unknown[])[0]).toBe('/api/saved-queries?datasource_id=ds1');
  });
});

describe('an expired session', () => {
  it('signs out on 401 and clears the workspace', async () => {
    useAuthStore.getState().login({ id: 'u', email: 'a@b.c', role: 'editor' }, 'old-token');
    useWorkspaceStore.getState().setActiveDatasource('ds1');
    stubFetch(401, { detail: 'Could not validate credentials' });
    const err = await api.datasources.list().catch((e) => e);
    expect(err.status).toBe(401);
    expect(errorMessage(err)).toMatch(/session has ended/);
    expect(useAuthStore.getState()).toMatchObject({ isAuthenticated: false, token: null, user: null });
    expect(useWorkspaceStore.getState().activeDatasourceId).toBeNull();
  });

  it('leaves a failed sign-in alone (no token yet)', async () => {
    useAuthStore.getState().logout();
    stubFetch(401, { detail: 'Incorrect email or password' });
    const err = await api.auth.login({ email: 'a@b.c', password: 'x' }).catch((e) => e);
    expect(errorMessage(err)).toBe('Incorrect email or password');
  });
});

describe('admin export', () => {
  it('sends the filters but not the paging, with the token', async () => {
    useAuthStore.getState().login({ id: 'u', email: 'a@b.c', role: 'admin' }, 'admin-token');
    const fetch = vi.fn(async () => new Response('id,email\n', { status: 200 }));
    vi.stubGlobal('fetch', fetch);
    const blob = await api.admin.exportCsv({ email: 'bob', action_type: 'execute', limit: 50, offset: 100 });
    expect(await blob.text()).toBe('id,email\n');
    const [url, init] = fetch.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('/api/admin/history/export.csv?email=bob&action_type=execute');
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer admin-token');
    useAuthStore.getState().logout();
  });
});
