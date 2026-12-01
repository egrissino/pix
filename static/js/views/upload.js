import { api } from '../api.js';
import { h } from '../dom.js';

const CONCURRENCY = 3;
const PRECHECK_MAX_BYTES = 512 * 1024 * 1024;
const FINISHED_ROW_LINGER_MS = 3_000;
export const ACCEPTED_FILES =
  'image/*,video/*,.heic,.heif,.jxl,.dng,.cr2,.cr3,.nef,.arw,.raf,.orf,.rw2,.pef,.srw,.mkv,.mts,.m2ts';

async function sha1Hex(file) {
  if (!globalThis.crypto?.subtle || file.size > PRECHECK_MAX_BYTES) {
    return null;
  }
  const digest = await crypto.subtle.digest('SHA-1', await file.arrayBuffer());
  return [...new Uint8Array(digest)].map((byte) => byte.toString(16).padStart(2, '0')).join('');
}

async function alreadyUploaded(file) {
  try {
    const checksum = await sha1Hex(file);
    if (!checksum) {
      return false;
    }
    const { results } = await api('/assets/bulk-upload-check', { method: 'POST', body: { assets: [{ id: 'file', checksum }] } });
    return results[0]?.reason === 'duplicate';
  } catch {
    return false;
  }
}

function uploadFile(file, onProgress) {
  return new Promise((resolve) => {
    const form = new FormData();
    const modified = new Date(file.lastModified || Date.now()).toISOString();
    form.append('deviceAssetId', `${file.name}-${file.size}-${file.lastModified}`);
    form.append('deviceId', 'WEB');
    form.append('fileCreatedAt', modified);
    form.append('fileModifiedAt', modified);
    form.append('assetData', file, file.name);

    const request = new XMLHttpRequest();
    request.open('POST', '/api/assets');
    request.responseType = 'json';
    request.upload.addEventListener('progress', (event) => {
      if (event.lengthComputable) {
        onProgress(event.loaded / event.total);
      }
    });
    request.addEventListener('load', () => {
      if (request.status === 200 || request.status === 201) {
        resolve({ outcome: request.response.status });
      } else {
        resolve({ outcome: 'failed', message: request.response?.detail ?? `HTTP ${request.status}` });
      }
    });
    request.addEventListener('error', () => resolve({ outcome: 'failed', message: 'Network error' }));
    request.send(form);
  });
}

export class UploadPanel {
  constructor() {
    this.queue = [];
    this.active = 0;
    this.counts = { created: 0, duplicate: 0, failed: 0 };
    this.total = 0;
    this.summary = h('p', { class: 'upload-summary' });
    this.list = h('ul', { class: 'upload-list' });
    this.element = h(
      'aside',
      { class: 'upload-panel', hidden: true, 'aria-live': 'polite' },
      h(
        'header',
        {},
        h('strong', {}, 'Uploads'),
        h('button', { type: 'button', class: 'icon-button', title: 'Close', onclick: () => this.dismiss() }, '✕'),
      ),
      this.summary,
      this.list,
    );
  }

  add(files) {
    for (const file of files) {
      this.queue.push(file);
      this.total += 1;
    }
    this.element.hidden = false;
    this.updateSummary();
    this.pump();
  }

  dismiss() {
    if (this.active === 0 && this.queue.length === 0) {
      this.element.hidden = true;
      this.total = 0;
      this.counts = { created: 0, duplicate: 0, failed: 0 };
      this.list.replaceChildren();
    }
  }

  pump() {
    while (this.active < CONCURRENCY && this.queue.length > 0) {
      this.start(this.queue.shift());
    }
  }

  async start(file) {
    this.active += 1;
    const progress = h('progress', { max: 1, value: 0 });
    const status = h('span', { class: 'upload-status' }, 'uploading');
    const row = h('li', {}, h('span', { class: 'upload-name', title: file.name }, file.name), status, progress);
    this.list.prepend(row);

    status.textContent = 'checking';
    const result = (await alreadyUploaded(file))
      ? { outcome: 'duplicate' }
      : await (async () => {
          status.textContent = 'uploading';
          return uploadFile(file, (fraction) => {
            progress.value = fraction;
          });
        })();
    this.active -= 1;
    this.counts[result.outcome] += 1;
    row.dataset.outcome = result.outcome;
    status.textContent = result.outcome === 'failed' ? result.message : result.outcome;
    progress.remove();
    if (result.outcome !== 'failed') {
      setTimeout(() => row.remove(), FINISHED_ROW_LINGER_MS);
    }
    this.updateSummary();
    this.pump();
  }

  updateSummary() {
    const finished = this.counts.created + this.counts.duplicate + this.counts.failed;
    const parts = [`${finished} of ${this.total} done`];
    if (this.counts.duplicate) {
      parts.push(`${this.counts.duplicate} already uploaded`);
    }
    if (this.counts.failed) {
      parts.push(`${this.counts.failed} failed`);
    }
    this.summary.textContent = parts.join(' · ');
  }
}
