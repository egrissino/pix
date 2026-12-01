import { api, setShareKey } from '../api.js';
import { h } from '../dom.js';
import { TimelineView } from './timeline.js';

function passwordForm(onUnlocked) {
  const input = h('input', { type: 'password', name: 'password', required: true, autofocus: true, autocomplete: 'off' });
  const error = h('p', { class: 'form-error', role: 'alert' });
  const form = h(
    'form',
    { class: 'auth-card' },
    h('header', { class: 'auth-brand' }, h('img', { src: '/icon-192.png', alt: '', width: 48, height: 48 }), h('h1', {}, 'Protected link')),
    h('p', { class: 'muted' }, 'Enter the password to view these photos.'),
    h('label', { class: 'field' }, h('span', {}, 'Password'), input),
    error,
    h('button', { type: 'submit', class: 'button primary' }, 'Open'),
  );
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    try {
      await api('/shared-links/login', { method: 'POST', body: { password: input.value } });
      await onUnlocked();
    } catch (failure) {
      error.textContent = failure.message;
    }
  });
  return h('main', { class: 'auth-page' }, form);
}

export class SharePage {
  constructor({ shareKey }) {
    setShareKey(shareKey);
    this.element = h('div', { class: 'share-page' }, h('p', { class: 'loading' }, 'Loading…'));
    this.view = null;
  }

  async start() {
    let link;
    try {
      link = await api('/shared-links/me');
    } catch (error) {
      if (error.status === 401 && error.message === 'Password required') {
        this.element.replaceChildren(passwordForm(() => this.start()));
      } else {
        this.element.replaceChildren(h('main', { class: 'auth-page' }, h('div', { class: 'auth-card' }, h('h1', {}, 'Link unavailable'), h('p', { class: 'muted' }, 'This link is invalid or has expired.'))));
      }
      return;
    }
    const title = link.album?.albumName || link.description || 'Shared photos';
    document.title = `${title} – Pix`;
    const header = h(
      'header',
      { class: 'app-header' },
      h('span', { class: 'brand' }, h('img', { src: '/icon-192.png', alt: '', width: 32, height: 32 }), h('span', {}, 'Pix')),
      h('div', { class: 'share-title' }, h('strong', {}, title), h('span', { class: 'muted' }, `Shared by ${link.ownerName} · ${link.assetCount} item${link.assetCount === 1 ? '' : 's'}`)),
    );
    this.view = new TimelineView({
      query: link.album ? { albumId: link.album.id } : {},
      emptyTitle: 'Nothing here',
      viewerOptions: { mode: 'shared', allowDownload: link.allowDownload },
      header: link.album?.description ? h('p', { class: 'page album-description' }, link.album.description) : null,
    });
    this.element.replaceChildren(header, h('main', { class: 'share-content' }, this.view.element));
    await this.view.start();
    this.view.update(new URLSearchParams(location.search));
  }

  update(params) {
    this.view?.update(params);
  }

  destroy() {
    this.view?.destroy();
    setShareKey(null);
  }
}
