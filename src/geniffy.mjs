const API_ORIGIN = 'https://api.geniffy.com';

export function createGeniffyClient(space) {
  const apiKey = process.env.GENIFFY_API_KEY?.trim();
  if (!apiKey) {
    throw new Error(`Set GENIFFY_API_KEY in the local .env or environment using a key limited to ${space}.`);
  }
  if (!/^gnf_live_[A-Za-z0-9_-]+$/.test(apiKey)) {
    throw new Error('GENIFFY_API_KEY must be a Geniffy key starting with gnf_live_.');
  }

  return async function request(method, path, body) {
    const url = new URL(`${API_ORIGIN}${path}`);
    const headers = {
      Accept: 'application/json',
      Authorization: `Bearer ${apiKey}`,
      'X-Geniffy-Space': space,
    };
    if (body !== undefined) {
      headers['Content-Type'] = 'application/json';
    }

    const operation = `${method} ${url.pathname}`;
    let response;
    try {
      response = await fetch(url, {
        method,
        headers,
        body: JSON.stringify(body),
        redirect: 'error',
        signal: AbortSignal.timeout(60_000),
      });
    } catch (error) {
      const code = error.cause?.code ?? error.name;
      throw new Error(`${operation} could not reach Geniffy (${code}).`);
    }

    const requestId = response.headers.get('x-request-id');
    const trace = requestId ? ` Request ID ${requestId}.` : '';
    if (!response.ok) {
      throw new Error(`${operation} returned HTTP ${response.status}.${trace}`);
    }

    try {
      return await response.json();
    } catch {
      throw new Error(`${operation} returned an invalid JSON response.${trace}`);
    }
  };
}
