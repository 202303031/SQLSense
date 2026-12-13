/**
 * Server-Sent Events parsing, kept free of fetch and DOM so it can be unit-tested.
 * An event is one or more `data:` lines ended by a blank line; several `data:` lines are
 * joined with "\n". Other fields (event:, id:, retry:) and comments (":") are ignored.
 */
export async function* parseSSE(chunks: AsyncIterable<string>): AsyncGenerator<unknown> {
  let buffer = '';
  let data: string[] = [];

  const flush = function* () {
    if (data.length) {
      const text = data.join('\n');
      data = [];
      yield JSON.parse(text);
    }
  };

  for await (const chunk of chunks) {
    buffer += chunk;
    const lines = buffer.split(/\r?\n/);
    buffer = lines.pop() ?? ''; // the last piece may be an incomplete line
    for (const line of lines) {
      if (line === '') {
        yield* flush();
      } else if (line.startsWith('data:')) {
        data.push(line.slice(5).replace(/^ /, ''));
      }
    }
  }
  // The stream may end without the blank line after its last event.
  if (buffer.startsWith('data:')) data.push(buffer.slice(5).replace(/^ /, ''));
  yield* flush();
}

/** Decode a fetch body into text chunks. */
export async function* textChunks(body: ReadableStream<Uint8Array>): AsyncGenerator<string> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      yield decoder.decode(value, { stream: true });
    }
    const rest = decoder.decode();
    if (rest) yield rest;
  } finally {
    reader.releaseLock();
  }
}
