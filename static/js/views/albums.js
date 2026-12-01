import { api, assetUrls } from '../api.js';
import { addToAlbumFlow, confirmDialog, createSharedLinkDialog, field, formDialog } from '../dialogs.js';
import { h } from '../dom.js';
import { navigate } from '../router.js';
import { pageHeader } from './pages.js';
import { TimelineView } from './timeline.js';

const dateRangeFormat = new Intl.DateTimeFormat(undefined, { month: 'short', year: 'numeric' });

function albumDateRange(album) {
  if (!album.startDate) {
    return null;
  }
  const start = dateRangeFormat.format(new Date(album.startDate));
  const end = dateRangeFormat.format(new Date(album.endDate));
  return start === end ? start : `${start} – ${end}`;
}

export function albumCard(album) {
  return h(
    'a',
    { class: 'album-card', href: `/albums/${album.id}` },
    h(
      'div',
      { class: 'album-cover' },
      album.albumThumbnailAssetId ? h('img', { src: assetUrls.thumbnail({ id: album.albumThumbnailAssetId }), alt: '', loading: 'lazy' }) : null,
    ),
    h('strong', {}, album.albumName || 'Untitled'),
    h(
      'span',
      { class: 'muted' },
      [`${album.assetCount} item${album.assetCount === 1 ? '' : 's'}`, album.shared ? 'Shared' : null, album.role !== 'owner' ? `by ${album.owner.name}` : null]
        .filter(Boolean)
        .join(' · '),
    ),
  );
}

export async function createAlbumDialog(assetIds = []) {
  return formDialog({
    title: 'New album',
    submitLabel: 'Create',
    fields: [field('Name', h('input', { name: 'albumName', required: true, autofocus: true, maxlength: 500 }))],
    onSubmit: (data) => api('/albums', { method: 'POST', body: { albumName: data.get('albumName'), assetIds } }),
  });
}

export class AlbumsPage {
  constructor() {
    this.grid = h('div', { class: 'album-grid' });
    this.empty = h('div', { class: 'empty-state', hidden: true }, h('h2', {}, 'No albums yet'), h('p', { class: 'muted' }, 'Create an album to group photos together.'));
    const create = h(
      'button',
      {
        type: 'button',
        class: 'button primary',
        onclick: async () => {
          const album = await createAlbumDialog();
          if (album) {
            navigate(`/albums/${album.id}`);
          }
        },
      },
      '+ New album',
    );
    this.element = h('div', { class: 'page' }, pageHeader('Albums', create), this.empty, this.grid);
  }

  async start() {
    const albums = await api('/albums');
    this.empty.hidden = albums.length > 0;
    this.grid.replaceChildren(...albums.map(albumCard));
  }
}

async function manageMembersDialog(album) {
  const users = await api('/users');
  const memberIds = new Set(album.albumUsers.map((member) => member.userId));
  const candidates = users.filter((user) => !memberIds.has(user.id));
  const userSelect = h(
    'select',
    { name: 'userId' },
    h('option', { value: '' }, candidates.length ? 'Choose a user…' : 'No other users'),
    ...candidates.map((user) => h('option', { value: user.id }, `${user.name || user.email} (${user.email})`)),
  );
  const roleSelect = h('select', { name: 'role' }, h('option', { value: 'editor' }, 'Can add and remove'), h('option', { value: 'viewer' }, 'View only'));
  const memberRows = album.albumUsers.map((member) =>
    h(
      'li',
      { class: 'member-row' },
      h('span', {}, `${member.name || member.email}`),
      h('span', { class: 'muted' }, member.role === 'editor' ? 'Can edit' : 'View only'),
      h(
        'button',
        {
          type: 'button',
          class: 'button small',
          onclick: async (event) => {
            await api(`/albums/${album.id}/user/${member.userId}`, { method: 'DELETE' });
            event.target.closest('li').remove();
          },
        },
        'Remove',
      ),
    ),
  );
  return formDialog({
    title: 'Share with users',
    submitLabel: 'Add',
    fields: [
      memberRows.length ? h('ul', { class: 'member-list' }, ...memberRows) : h('p', { class: 'muted' }, 'Not shared with anyone yet.'),
      field('User', userSelect),
      field('Permission', roleSelect),
    ],
    onSubmit: async (data) => {
      if (!data.get('userId')) {
        return true;
      }
      return api(`/albums/${album.id}/users`, {
        method: 'PUT',
        body: { albumUsers: [{ userId: data.get('userId'), role: data.get('role') }] },
      });
    },
  });
}

export class AlbumPage {
  constructor({ albumId, user }) {
    this.albumId = albumId;
    this.user = user;
    this.title = h('h1', {}, '…');
    this.meta = h('p', { class: 'muted album-meta' });
    this.description = h('p', { class: 'album-description' });
    this.controls = h('div', { class: 'page-controls' });
    const header = h('div', { class: 'album-header' }, h('div', { class: 'page-header' }, this.title, h('span', { class: 'spacer' }), this.controls), this.meta, this.description);
    this.view = new TimelineView({
      query: { albumId },
      emptyTitle: 'This album is empty',
      emptyText: 'Select photos on the Photos page and choose "Add to album".',
      viewerOptions: { currentUserId: user.id },
      header,
      actions: [
        {
          label: 'Remove from album',
          run: async (ids) => {
            await api(`/albums/${albumId}/assets`, { method: 'DELETE', body: { ids } });
            await this.reload();
          },
        },
        {
          label: 'Add to another album',
          run: async (ids) => {
            if (await addToAlbumFlow(ids)) {
              this.view.selection.clear();
            }
          },
        },
      ],
    });
    this.element = this.view.element;
  }

  async start() {
    await Promise.all([this.loadAlbum(), this.view.start()]);
  }

  destroy() {
    this.view.destroy();
  }

  update(params) {
    this.view.update(params);
  }

  onAssetEvent() {
    this.view.onAssetEvent();
  }

  async reload() {
    await Promise.all([this.loadAlbum(), this.view.afterBulkChange()]);
  }

  async loadAlbum() {
    let album;
    try {
      album = await api(`/albums/${this.albumId}`);
    } catch (error) {
      this.title.textContent = error.status === 404 ? 'Album not found' : error.message;
      return;
    }
    this.album = album;
    this.title.textContent = album.albumName || 'Untitled';
    this.description.textContent = album.description;
    this.meta.textContent = [
      `${album.assetCount} item${album.assetCount === 1 ? '' : 's'}`,
      albumDateRange(album),
      album.role === 'owner' ? null : `Owned by ${album.owner.name || album.owner.email}`,
      album.albumUsers.length ? `Shared with ${album.albumUsers.map((member) => member.name || member.email).join(', ')}` : null,
    ]
      .filter(Boolean)
      .join(' · ');
    this.renderControls();
  }

  renderControls() {
    const album = this.album;
    const button = (label, onclick, extra = '') => h('button', { type: 'button', class: `button ${extra}`, onclick }, label);
    const controls = [];
    if (album.role === 'owner') {
      controls.push(
        button('Share', async () => {
          if (await manageMembersDialog(album)) {
            await this.loadAlbum();
          }
        }),
        button('Get link', () => createSharedLinkDialog({ type: 'ALBUM', albumId: album.id }).then(() => this.loadAlbum())),
        button('Edit', () => this.editDialog()),
        button(
          'Delete',
          async () => {
            const confirmed = await confirmDialog({
              title: 'Delete album?',
              message: 'The photos stay in your library; only the album is removed.',
              confirmLabel: 'Delete album',
              danger: true,
            });
            if (confirmed) {
              await api(`/albums/${album.id}`, { method: 'DELETE' });
              navigate('/albums');
            }
          },
          'danger',
        ),
      );
    } else {
      controls.push(
        button('Leave', async () => {
          if (await confirmDialog({ title: 'Leave album?', message: 'You will lose access to this album.', confirmLabel: 'Leave' })) {
            await api(`/albums/${album.id}/user/${this.user.id}`, { method: 'DELETE' });
            navigate('/sharing');
          }
        }),
      );
    }
    this.controls.replaceChildren(...controls);
  }

  async editDialog() {
    const saved = await formDialog({
      title: 'Edit album',
      fields: [
        field('Name', h('input', { name: 'albumName', value: this.album.albumName, maxlength: 500 })),
        field('Description', h('textarea', { name: 'description', rows: 4, maxlength: 10000 }, this.album.description)),
      ],
      onSubmit: (data) =>
        api(`/albums/${this.albumId}`, { method: 'PATCH', body: { albumName: data.get('albumName'), description: data.get('description') } }),
    });
    if (saved) {
      await this.loadAlbum();
    }
  }
}
