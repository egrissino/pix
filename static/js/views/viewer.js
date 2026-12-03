import { api, assetUrls } from '../api.js';
import { addToAlbumFlow, confirmDialog } from '../dialogs.js';
import { formatBytes, formatLocalDateTime, h } from '../dom.js';
import { features } from '../features.js';
import { navigate } from '../router.js';

function infoRow(label, value) {
  return value ? [h('dt', {}, label), h('dd', {}, value)] : [];
}

function joinParts(...parts) {
  return parts.filter(Boolean).join(' · ');
}

function describeExposure(exif) {
  return joinParts(
    exif.fNumber && `ƒ/${exif.fNumber}`,
    exif.exposureTime && `${exif.exposureTime} s`,
    exif.focalLength && `${exif.focalLength} mm`,
    exif.iso && `ISO ${exif.iso}`,
  );
}

function toolbarButton(label, title, onclick) {
  return h('button', { type: 'button', class: 'icon-button', title, onclick }, label);
}

export class Viewer {
  constructor({ onClose, onNavigate, getNeighbor, onChange, onRemoved, mode = 'owner', currentUserId = null, allowDownload = true }) {
    Object.assign(this, { onClose, onNavigate, getNeighbor, onChange, onRemoved, mode, currentUserId, allowDownload });
    this.asset = null;
    this.loadToken = 0;
    this.stage = h('div', { class: 'viewer-stage' });
    this.info = h('aside', { class: 'viewer-info', hidden: true });
    this.actions = h('div', { class: 'viewer-actions' });
    this.element = h(
      'div',
      { class: 'viewer', hidden: true, role: 'dialog', 'aria-modal': 'true' },
      h('div', { class: 'viewer-toolbar' }, toolbarButton('✕', 'Close (Esc)', () => this.onClose()), h('span', { class: 'spacer' }), this.actions),
      h('button', { type: 'button', class: 'viewer-nav previous', title: 'Previous (←)', onclick: () => this.go(-1) }, '‹'),
      this.stage,
      h('button', { type: 'button', class: 'viewer-nav next', title: 'Next (→)', onclick: () => this.go(1) }, '›'),
      this.info,
    );
    this.onKeyDown = (event) => this.handleKey(event);
  }

  get isOwner() {
    return this.mode !== 'shared' && this.asset && this.asset.ownerId === this.currentUserId;
  }

  async show(assetId) {
    const token = ++this.loadToken;
    if (this.element.hidden) {
      this.element.hidden = false;
      document.body.classList.add('no-scroll');
      document.addEventListener('keydown', this.onKeyDown);
    }
    try {
      const asset = await api(`/assets/${assetId}`);
      if (token === this.loadToken) {
        this.render(asset);
      }
    } catch (error) {
      if (token === this.loadToken) {
        this.stage.replaceChildren(h('p', { class: 'muted' }, error.message));
      }
    }
  }

  hide() {
    this.loadToken += 1;
    if (this.element.hidden) {
      return;
    }
    this.element.hidden = true;
    this.stage.replaceChildren();
    this.asset = null;
    document.body.classList.remove('no-scroll');
    document.removeEventListener('keydown', this.onKeyDown);
  }

  render(asset) {
    this.asset = asset;
    const fallback = h('p', { class: 'muted' }, 'Still processing…');
    const media =
      asset.type === 'VIDEO'
        ? h('video', {
            src: assetUrls.playback(asset),
            poster: asset.hasThumbnail ? assetUrls.preview(asset) : null,
            controls: true,
            autoplay: true,
            playsinline: true,
          })
        : h('img', { src: assetUrls.preview(asset), alt: asset.originalFileName });
    media.addEventListener('error', () => media.replaceWith(fallback));
    this.stage.replaceChildren(asset.livePhotoVideoId ? this.livePhoto(asset, media) : media);
    this.renderActions();
    this.renderInfo();
  }

  livePhoto(asset, still) {
    const motion = h('video', {
      class: 'live-motion',
      src: assetUrls.playback({ id: asset.livePhotoVideoId, updatedAt: asset.updatedAt }),
      muted: true,
      playsinline: true,
      preload: 'auto',
    });
    motion.muted = true;
    const wrap = h('div', { class: 'live-photo' }, still, motion);
    const play = () => {
      wrap.classList.add('playing');
      motion.currentTime = 0;
      motion.play().catch(() => wrap.classList.remove('playing'));
    };
    motion.addEventListener('ended', () => wrap.classList.remove('playing'));
    const button = h('button', { type: 'button', class: 'live-button', title: 'Play Live Photo (l)', onclick: play }, '◉ LIVE');
    button.addEventListener('mouseenter', play);
    wrap.append(button);
    this.playLive = play;
    return wrap;
  }

  renderActions() {
    const asset = this.asset;
    const buttons = [];
    if (this.isOwner && this.mode === 'trash') {
      buttons.push(toolbarButton('↺', 'Restore', () => this.restore()));
      buttons.push(toolbarButton('🗑', 'Delete permanently', () => this.remove(true)));
    } else if (this.isOwner) {
      const favorite = toolbarButton(asset.isFavorite ? '♥' : '♡', asset.isFavorite ? 'Unfavorite (f)' : 'Favorite (f)', () => this.toggleFavorite());
      favorite.classList.toggle('active', asset.isFavorite);
      buttons.push(favorite);
      buttons.push(toolbarButton('⊞', 'Add to album', () => addToAlbumFlow([asset.id])));
      buttons.push(
        toolbarButton(asset.visibility === 'archive' ? '⇡' : '⇣', asset.visibility === 'archive' ? 'Unarchive' : 'Archive', () =>
          this.toggleArchive(),
        ),
      );
      if (features.photoc && asset.type === 'IMAGE' && !asset.isOffline) {
        buttons.push(toolbarButton('✎', 'Edit in PhotoC', () => this.editInPhotoc()));
      }
    }
    if (this.allowDownload) {
      buttons.push(h('a', { class: 'icon-button', title: 'Download', href: assetUrls.original(asset), download: asset.originalFileName || '' }, '⬇'));
    }
    buttons.push(toolbarButton('ⓘ', 'Info (i)', () => this.toggleInfo()));
    if (this.isOwner && this.mode !== 'trash') {
      buttons.push(toolbarButton('🗑', 'Move to trash (Delete)', () => this.remove(false)));
    }
    this.actions.replaceChildren(...buttons);
  }

  async editInPhotoc() {
    try {
      const session = await api('/photoc/sessions', { method: 'POST', body: { assetId: this.asset.id } });
      navigate(`/edit/${session.id}`);
    } catch (error) {
      await confirmDialog({ title: 'PhotoC could not start', message: error.message, confirmLabel: 'OK' });
    }
  }

  renderInfo() {
    const asset = this.asset;
    const exif = asset.exifInfo;
    if (!exif) {
      this.info.replaceChildren(h('h2', {}, 'Details'), h('p', { class: 'muted' }, 'Details are hidden for this link.'));
      return;
    }
    const dimensions = asset.width && asset.height ? `${asset.width} × ${asset.height}` : null;
    const location = typeof exif.latitude === 'number' ? `${exif.latitude.toFixed(5)}, ${exif.longitude.toFixed(5)}` : null;
    this.info.replaceChildren(
      h('h2', {}, 'Details'),
      exif.description ? h('p', { class: 'description' }, exif.description) : null,
      h(
        'dl',
        {},
        ...infoRow('Date', joinParts(formatLocalDateTime(asset.localDateTime), exif.timeZone && `UTC${exif.timeZone}`)),
        ...infoRow('File', asset.originalFileName),
        ...infoRow('Size', joinParts(dimensions, formatBytes(asset.fileSize))),
        ...infoRow('Camera', joinParts(exif.make, exif.model)),
        ...infoRow('Lens', exif.lensModel),
        ...infoRow('Exposure', describeExposure(exif)),
        ...infoRow('Location', location),
      ),
    );
  }

  toggleInfo() {
    this.info.hidden = !this.info.hidden;
  }

  async update(changes) {
    this.asset = await api(`/assets/${this.asset.id}`, { method: 'PUT', body: changes });
    this.renderActions();
    this.onChange?.(this.asset);
  }

  toggleFavorite() {
    return this.isOwner && this.update({ isFavorite: !this.asset.isFavorite });
  }

  toggleArchive() {
    return this.update({ visibility: this.asset.visibility === 'archive' ? 'timeline' : 'archive' });
  }

  async removeAndAdvance(request) {
    const removedId = this.asset.id;
    const nextId = (await this.getNeighbor(removedId, 1)) ?? (await this.getNeighbor(removedId, -1));
    await request(removedId);
    await this.onRemoved?.();
    if (nextId) {
      this.onNavigate(nextId);
    } else {
      this.onClose();
    }
  }

  async remove(force) {
    if (force) {
      const confirmed = await confirmDialog({
        title: 'Delete permanently?',
        message: 'This cannot be undone.',
        confirmLabel: 'Delete',
        danger: true,
      });
      if (!confirmed) {
        return;
      }
    }
    await this.removeAndAdvance((id) => api('/assets', { method: 'DELETE', body: { ids: [id], force } }));
  }

  restore() {
    return this.removeAndAdvance((id) => api('/trash/restore/assets', { method: 'POST', body: { ids: [id] } }));
  }

  async go(step) {
    if (!this.asset) {
      return;
    }
    const neighborId = await this.getNeighbor(this.asset.id, step);
    if (neighborId) {
      this.onNavigate(neighborId);
    }
  }

  handleKey(event) {
    if (event.target.closest?.('input, textarea, dialog')) {
      return;
    }
    const actions = {
      Escape: () => this.onClose(),
      ArrowLeft: () => this.go(-1),
      ArrowRight: () => this.go(1),
      i: () => this.toggleInfo(),
      f: () => this.toggleFavorite(),
      l: () => this.asset?.livePhotoVideoId && this.playLive?.(),
      Delete: () => this.isOwner && this.remove(this.mode === 'trash'),
    };
    const action = actions[event.key];
    if (action) {
      event.preventDefault();
      action();
    }
  }
}
