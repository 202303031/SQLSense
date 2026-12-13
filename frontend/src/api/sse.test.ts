import { describe, expect, it } from 'vitest';
import { parseSSE } from './sse';

async function* from(chunks: string[]) {
  for (const c of chunks) yield c;
}

async function collect(chunks: string[]) {
  const out: unknown[] = [];
  for await (const ev of parseSSE(from(chunks))) out.push(ev);
  return out;
}

describe('parseSSE', () => {
  it('parses events split across chunks, mid-line and mid-JSON', async () => {
    expect(await collect(['data: {"step":"gen', 'erate"}\n', '\ndata: {"a"', ':1}\n\n'])).toEqual([
      { step: 'generate' }, { a: 1 },
    ]);
  });

  it('yields the last event when the stream ends without a blank line', async () => {
    expect(await collect(['data: {"x":1}\n\ndata: {"x":2}'])).toEqual([{ x: 1 }, { x: 2 }]);
    expect(await collect(['data: {"x":3}\n'])).toEqual([{ x: 3 }]);
  });

  it('handles CRLF, data without a space, joined data lines and ignores other fields', async () => {
    expect(await collect([': comment\r\nevent: step\r\ndata:{"y":\r\ndata: 2}\r\n\r\n'])).toEqual([{ y: 2 }]);
  });
});
