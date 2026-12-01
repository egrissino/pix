import { api, assetUrls } from '../api.js';
import { confirmDialog, copyText, sharedLinkUrl, showLinkDialog } from '../dialogs.js';
import { h } from '../dom.js';
import { albumCard } from './albums.js';
import { pageHeader } from './pages.js';

const expiryFormat = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });

function linkTitle(link) {
  if (link.type === 'ALBUM') {
    return link.albumName || 'Untitled album';
  }
  return link.description || `${link.assetCount} item${link.assetCount === 1 ? '' : 's'}`;
}

function linkDetails(link) {
  const expired = link.expiresAt && new Date(link.expiresAt) < new Date();
  return [
    link.type === 'ALBUM' ? 'Album' : 'Individual items',
    link.expiresAt ? `${expired ? 'Expired' : 'Expires'} ${expiryFormat.format(new Date(link.expiresAt))}` : 'Never expires',
    link.hasPassword ? 'Password' : null,
    link.allowDownload ? null : 'No downloads',
    link.showMetadata ? null : 'Metadata hidden',
  ]
    .filter(Boolean)
    .join(' · ');
}

export class SharingPage {
  constructor() {
    this.albums = h('div', { class: 'album-grid' });
    this.links = h('ul', { class: 'link-list' });
    this.element = h(
      'div',
      { class: 'page' },
      pageHeader('Sharing'),
      h('h2', { class: 'section-title' }, 'Shared albums'),
      this.albums,
      h('h2', { class: 'section-title' }, 'Shared links'),
      this.links,
    );
  }

  async start() {
    const [albums, links] = await Promise.all([api('/albums?shared=true'), api('/shared-links')]);
    this.albums.replaceChildren(...(albums.length ? albums.map(albumCard) : [h('p', { class: 'muted' }, 'No shared albums.')]));
    this.links.replaceChildren(...(links.length ? links.map((link) => this.linkRow(link)) : [h('p', { class: 'muted' }, 'No shared links.')]));
  }

  linkRow(link) {
    const coverId = link.coverAssetId;
    const copy = h('button', { type: 'button', class: 'button small' }, 'Copy link');
    copy.addEventListener('click', async () => {
      copy.textContent = (await copyText(sharedLinkUrl(link.key))) ? 'Copied' : sharedLinkUrl(link.key);
    });
    const remove = h(
      'button',
      {
        type: 'button',
        class: 'button small danger',
        onclick: async () => {
          if (await confirmDialog({ title: 'Delete link?', message: 'People with this link will lose access.', confirmLabel: 'Delete', danger: true })) {
            await api(`/shared-links/${link.id}`, { method: 'DELETE' });
            await this.start();
          }
        },
      },
      'Delete',
    );
    const qr = h(
      'button',
      { type: 'button', class: 'button small', onclick: () => showLinkDialog(linkTitle(link), sharedLinkUrl(link.key), `/api/shared-links/${link.id}/qr.svg`) },
      'QR',
    );
    return h(
      'li',
      { class: 'link-item' },
      h('div', { class: 'link-cover' }, coverId ? h('img', { src: assetUrls.thumbnail({ id: coverId }), alt: '', loading: 'lazy' }) : null),
      h(
        'div',
        { class: 'link-text' },
        h('a', { href: `/share/${link.key}`, target: '_blank', rel: 'noopener' }, linkTitle(link)),
        h('span', { class: 'muted' }, linkDetails(link)),
      ),
      copy,
      qr,
      remove,
    );
  }
}
