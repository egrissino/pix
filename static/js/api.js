export const UNAUTHORIZED_EVENT = 'pix:unauthorized';

let shareKey = null;

export function setShareKey(key) {
  shareKey = key;
}

export class ApiError extends Error {
  constructor(status, body) {
    const detail = body?.detail;
    super(typeof detail === 'string' ? detail : (detail?.[0]?.msg ?? `Request failed with status ${status}`));
    this.status = status;
    this.body = body;
  }
}

export async function api(path, { method = 'GET', body, headers = {} } = {}) {
  const init = { method, credentials: 'same-origin', headers: { Accept: 'application/json', ...headers } };
  if (shareKey) {
    init.headers['x-pix-share-key'] = shareKey;
  }
  if (body instanceof FormData || body instanceof Blob) {
    init.body = body;
  } else if (body !== undefined) {
    init.body = JSON.stringify(body);
    init.headers['Content-Type'] = 'application/json';
  }

  const response = await fetch(`/api${path}`, init);
  const isJson = response.headers.get('Content-Type')?.includes('application/json');
  const payload = response.status === 204 ? null : isJson ? await response.json() : await response.text();
  if (!response.ok) {
    if (response.status === 401 && !shareKey && !path.startsWith('/auth/')) {
      dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT));
    }
    throw new ApiError(response.status, payload);
  }
  return payload;
}

function assetUrl(asset, suffix, params = {}) {
  const query = new URLSearchParams(params);
  if (asset.updatedAt) {
    query.set('c', asset.updatedAt);
  }
  if (shareKey) {
    query.set('key', shareKey);
  }
  const text = query.toString();
  return `/api/assets/${asset.id}${suffix}${text ? `?${text}` : ''}`;
}

export const assetUrls = {
  thumbnail: (asset) => assetUrl(asset, '/thumbnail'),
  preview: (asset) => assetUrl(asset, '/thumbnail', { size: 'preview' }),
  original: (asset) => assetUrl({ id: asset.id }, '/original'),
  playback: (asset) => assetUrl(asset, '/video/playback'),
};
