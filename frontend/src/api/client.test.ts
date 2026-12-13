import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, api, errorMessage } from './client';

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
