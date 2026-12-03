import { h } from './dom.js';
import { navigate } from './router.js';
import { connectSocket } from './socket.js';
import { ACCEPTED_FILES, UploadPanel } from './views/upload.js';

const ASSET_EVENTS = new Set(['asset.uploaded', 'asset.updated']);

const NAV_ITEMS = [
  { path: '/photos', label: 'Photos', icon: '▦' },
  { path: '/favorites', label: 'Favorites', icon: '♡' },
  { path: '/albums', label: 'Albums', icon: '⊞' },
  { path: '/sharing', label: 'Sharing', icon: '⇪' },
  { path: '/archive', label: 'Archive', icon: '⇣' },
  { path: '/trash', label: 'Trash', icon: '🗑' },
];

export class AppShell {
  constructor({ user, features, onLogout }) {
    this.user = user;
    this.page = null;
    this.pageKey = null;
    this.uploader = new UploadPanel();

    const fileInput = h('input', { type: 'file', multiple: true, accept: ACCEPTED_FILES, hidden: true });
    fileInput.addEventListener('change', () => {
      this.uploader.add([...fileInput.files]);
      fileInput.value = '';
    });
    const placeholder = features.smartSearch ? 'Search your photos, e.g. "sunset over water"' : 'Search by file name, camera, description…';
    this.searchInput = h('input', { type: 'search', name: 'q', placeholder, 'aria-label': 'Search' });
    const searchForm = h('form', { class: 'search-form', role: 'search' }, this.searchInput);
    searchForm.addEventListener('submit', (event) => {
      event.preventDefault();
      const query = this.searchInput.value.trim();
      navigate(query ? `/search?q=${encodeURIComponent(query)}` : '/search');
    });

    const items = [...NAV_ITEMS];
    if (user.isAdmin) {
      items.push({ path: '/admin', label: 'Administration', icon: '⚙' });
    }
    this.navLinks = items.map((item) =>
      h('a', { href: item.path, class: 'nav-link', dataset: { path: item.path } }, h('span', { class: 'nav-icon' }, item.icon), item.label),
    );
    const accountLink = h('a', { href: '/account', class: 'nav-link', dataset: { path: '/account' } }, h('span', { class: 'nav-icon' }, '☺'), h('span', { class: 'nav-label' }, 'Account', h('span', { class: 'nav-detail' }, user.name || user.email)));
    const logoutLink = h('button', { type: 'button', class: 'nav-link nav-button', onclick: onLogout }, h('span', { class: 'nav-icon' }, '⏻'), 'Log out');
    this.nav = h('nav', { class: 'sidebar' }, ...this.navLinks, h('div', { class: 'sidebar-account' }, accountLink, logoutLink));
    this.navLinks.push(accountLink);
    this.content = h('main', { class: 'shell-content' });
    this.element = h(
      'div',
      { class: 'app-shell' },
      h(
        'header',
        { class: 'app-header' },
        h('button', { type: 'button', class: 'icon-button menu-toggle', title: 'Menu', onclick: () => this.nav.classList.toggle('open') }, '☰'),
        h('a', { class: 'brand', href: '/photos' }, h('img', { src: '/icon-192.png', alt: '', width: 32, height: 32 }), h('span', {}, 'Pix')),
        searchForm,
        h('label', { class: 'button primary' }, '⬆ Upload', fileInput),
        h('a', { class: 'user-chip', href: '/account', title: 'Account settings' }, user.name || user.email),
        h('button', { type: 'button', class: 'button header-logout', onclick: onLogout }, 'Log out'),
      ),
      h('div', { class: 'shell-body' }, this.nav, this.content),
      this.uploader.element,
    );
  }

  start() {
    this.closeSocket = connectSocket({
      onEvent: (event) => {
        if (ASSET_EVENTS.has(event)) {
          this.page?.onAssetEvent?.();
        }
      },
    });
    this.onDragOver = (event) => {
      if (event.dataTransfer?.types.includes('Files')) {
        event.preventDefault();
        this.element.classList.add('dragging');
      }
    };
    this.onDragLeave = (event) => {
      if (!event.relatedTarget) {
        this.element.classList.remove('dragging');
      }
    };
    this.onDrop = (event) => {
      if (event.dataTransfer?.files.length) {
        event.preventDefault();
        this.uploader.add([...event.dataTransfer.files]);
      }
      this.element.classList.remove('dragging');
    };
    document.addEventListener('dragover', this.onDragOver);
    document.addEventListener('dragleave', this.onDragLeave);
    document.addEventListener('drop', this.onDrop);
  }

  destroy() {
    this.page?.destroy?.();
    this.closeSocket?.();
    document.removeEventListener('dragover', this.onDragOver);
    document.removeEventListener('dragleave', this.onDragLeave);
    document.removeEventListener('drop', this.onDrop);
  }

  show(key, createPage, params) {
    if (this.pageKey !== key) {
      this.page?.destroy?.();
      this.page = createPage();
      this.pageKey = key;
      this.content.replaceChildren(this.page.element);
      this.nav.classList.remove('open');
      for (const link of this.navLinks) {
        link.classList.toggle('active', key === link.dataset.path || key.startsWith(`${link.dataset.path}/`));
      }
      this.page.start?.();
    }
    if (key !== '/search') {
      this.searchInput.value = '';
    }
    this.page.update?.(params);
  }
}
