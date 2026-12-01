import { api } from '../api.js';
import { addToAlbumFlow, confirmDialog, createSharedLinkDialog } from '../dialogs.js';
import { h } from '../dom.js';
import { TimelineView } from './timeline.js';

export function ownerActions(getView, kind) {
  const refresh = () => getView().afterBulkChange();
  const update = (label, body) => ({
    label,
    run: async (ids) => {
      await api('/assets', { method: 'PUT', body: { ids, ...body } });
      await refresh();
    },
  });
  const addToAlbum = {
    label: 'Add to album',
    run: async (ids) => {
      if (await addToAlbumFlow(ids)) {
        getView().selection.clear();
      }
    },
  };
  const share = {
    label: 'Share link',
    run: async (ids) => {
      if (await createSharedLinkDialog({ type: 'INDIVIDUAL', assetIds: ids })) {
        getView().selection.clear();
      }
    },
  };
  const trash = {
    label: 'Delete',
    danger: true,
    run: async (ids) => {
      await api('/assets', { method: 'DELETE', body: { ids } });
      await refresh();
    },
  };
  const sets = {
    photos: [update('Favorite', { isFavorite: true }), addToAlbum, share, update('Archive', { visibility: 'archive' }), trash],
    favorites: [update('Unfavorite', { isFavorite: false }), addToAlbum, share, trash],
    archive: [update('Unarchive', { visibility: 'timeline' }), addToAlbum, share, trash],
  };
  return sets[kind];
}

export function pageHeader(title, ...controls) {
  return h('div', { class: 'page-header' }, h('h1', {}, title), h('span', { class: 'spacer' }), ...controls);
}

export function createLibraryPage(kind, user) {
  const config = {
    photos: { query: {}, title: null, emptyTitle: 'No photos yet', emptyText: 'Upload photos and videos, or drop them anywhere on this page.' },
    favorites: { query: { isFavorite: true }, title: 'Favorites', emptyTitle: 'No favorites', emptyText: 'Press ♡ on a photo to add it here.' },
    archive: { query: { visibility: 'archive' }, title: 'Archive', emptyTitle: 'Archive is empty', emptyText: 'Archived photos are hidden from the main timeline.' },
  }[kind];
  let view;
  view = new TimelineView({
    query: config.query,
    emptyTitle: config.emptyTitle,
    emptyText: config.emptyText,
    actions: ownerActions(() => view, kind),
    viewerOptions: { currentUserId: user.id },
    header: config.title ? pageHeader(config.title) : null,
  });
  return view;
}

export function createTrashPage(user) {
  let view;
  const run = (request) => async () => {
    await request();
    await view.afterBulkChange();
  };
  const restoreAll = h('button', { type: 'button', class: 'button', onclick: run(() => api('/trash/restore', { method: 'POST' })) }, 'Restore all');
  const empty = h(
    'button',
    {
      type: 'button',
      class: 'button danger',
      onclick: async () => {
        const confirmed = await confirmDialog({
          title: 'Empty trash?',
          message: 'Everything in the trash will be deleted permanently.',
          confirmLabel: 'Empty trash',
          danger: true,
        });
        if (confirmed) {
          await run(() => api('/trash/empty', { method: 'POST' }))();
        }
      },
    },
    'Empty trash',
  );
  view = new TimelineView({
    query: { isTrashed: true },
    emptyTitle: 'Trash is empty',
    emptyText: 'Deleted items stay here for a while before being removed permanently.',
    viewerOptions: { currentUserId: user.id, mode: 'trash' },
    header: pageHeader('Trash', restoreAll, empty),
    actions: [
      {
        label: 'Restore',
        run: async (ids) => {
          await api('/trash/restore/assets', { method: 'POST', body: { ids } });
          await view.afterBulkChange();
        },
      },
      {
        label: 'Delete permanently',
        danger: true,
        run: async (ids) => {
          const confirmed = await confirmDialog({
            title: `Delete ${ids.length} item${ids.length === 1 ? '' : 's'} permanently?`,
            message: 'This cannot be undone.',
            confirmLabel: 'Delete',
            danger: true,
          });
          if (confirmed) {
            await api('/assets', { method: 'DELETE', body: { ids, force: true } });
            await view.afterBulkChange();
          }
        },
      },
    ],
  });
  return view;
}
