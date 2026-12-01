import { api } from '../api.js';
import { checkbox, confirmDialog, field, formDialog } from '../dialogs.js';
import { formatBytes, h, plural } from '../dom.js';
import { pageHeader } from './pages.js';

const GIB = 1024 ** 3;
const JOB_POLL_MS = 3_000;
const TABS = [
  { id: 'users', label: 'Users' },
  { id: 'libraries', label: 'Libraries' },
  { id: 'jobs', label: 'Jobs' },
  { id: 'settings', label: 'Settings' },
  { id: 'statistics', label: 'Statistics' },
];
const JOB_LABELS = {
  metadata: 'Extract metadata',
  thumbnails: 'Generate thumbnails',
  video: 'Transcode videos',
  smartSearch: 'Smart search (CLIP)',
  storageTemplate: 'Apply storage template',
};

function quotaInput(bytes) {
  return h('input', { name: 'quota', type: 'number', min: 0, step: 'any', value: bytes === null || bytes === undefined ? '' : String(bytes / GIB) });
}

function parseQuota(value) {
  return value === '' ? null : Math.round(Number(value) * GIB);
}

function table(headers, rows) {
  return h('table', { class: 'data-table' }, h('thead', {}, h('tr', {}, ...headers.map((title) => h('th', {}, title)))), h('tbody', {}, ...rows));
}

function statTile(label, value) {
  return h('div', { class: 'stat-tile' }, h('span', { class: 'muted' }, label), h('strong', {}, value));
}

export class AdminPage {
  constructor({ user }) {
    this.user = user;
    this.tabs = h(
      'nav',
      { class: 'tabs' },
      ...TABS.map((tab) => h('a', { href: `/admin?tab=${tab.id}`, class: 'tab', dataset: { tab: tab.id } }, tab.label)),
    );
    this.body = h('div', { class: 'admin-body' });
    this.element = h('div', { class: 'page' }, pageHeader('Administration'), this.tabs, this.body);
  }

  destroy() {
    clearInterval(this.poll);
  }

  update(params) {
    const tab = TABS.some((item) => item.id === params.get('tab')) ? params.get('tab') : 'users';
    if (tab === this.tab) {
      return;
    }
    this.tab = tab;
    clearInterval(this.poll);
    for (const link of this.tabs.children) {
      link.classList.toggle('active', link.dataset.tab === tab);
    }
    this.body.replaceChildren(h('p', { class: 'muted' }, 'Loading…'));
    ({ users: () => this.showUsers(), libraries: () => this.showLibraries(), jobs: () => this.showJobs(), settings: () => this.showSettings(), statistics: () => this.showStatistics() })[tab]();
  }

  async showUsers() {
    const [users, stats] = await Promise.all([api('/admin/users'), api('/server/statistics')]);
    const usage = new Map(stats.usageByUser.map((entry) => [entry.userId, entry]));
    const rows = users.map((user) => {
      const entry = usage.get(user.id);
      return h(
        'tr',
        {},
        h('td', {}, user.name || '—', user.isAdmin ? h('span', { class: 'badge' }, 'admin') : null),
        h('td', {}, user.email),
        h('td', {}, `${formatBytes(entry?.usage ?? 0)}${user.quotaSizeInBytes !== null ? ` / ${formatBytes(user.quotaSizeInBytes)}` : ''}`),
        h('td', {}, `${plural(entry?.photos ?? 0, 'photo')} · ${plural(entry?.videos ?? 0, 'video')}`),
        h(
          'td',
          { class: 'row-actions' },
          h('button', { type: 'button', class: 'button small', onclick: () => this.editUser(user) }, 'Edit'),
          user.id === this.user.id ? null : h('button', { type: 'button', class: 'button small danger', onclick: () => this.deleteUser(user) }, 'Delete'),
        ),
      );
    });
    const create = h('button', { type: 'button', class: 'button primary', onclick: () => this.createUser() }, '+ New user');
    this.body.replaceChildren(h('div', { class: 'toolbar' }, create), table(['Name', 'Email', 'Storage', 'Library', ''], rows));
  }

  async createUser() {
    const created = await formDialog({
      title: 'New user',
      submitLabel: 'Create',
      fields: [
        field('Name', h('input', { name: 'name', required: true })),
        field('Email', h('input', { name: 'email', type: 'email', required: true })),
        field('Password', h('input', { name: 'password', type: 'password', minlength: 8, required: true, autocomplete: 'new-password' })),
        field('Quota (GiB)', quotaInput(null), 'Leave empty for unlimited'),
        checkbox('shouldChangePassword', 'Require password change at first login', true),
        checkbox('isAdmin', 'Administrator', false),
      ],
      onSubmit: (data) =>
        api('/admin/users', {
          method: 'POST',
          body: {
            name: data.get('name'),
            email: data.get('email'),
            password: data.get('password'),
            quotaSizeInBytes: parseQuota(data.get('quota')),
            shouldChangePassword: data.has('shouldChangePassword'),
            isAdmin: data.has('isAdmin'),
          },
        }),
    });
    if (created) {
      await this.showUsers();
    }
  }

  async editUser(user) {
    const saved = await formDialog({
      title: `Edit ${user.name || user.email}`,
      fields: [
        field('Name', h('input', { name: 'name', value: user.name })),
        field('Email', h('input', { name: 'email', type: 'email', value: user.email, required: true })),
        field('Quota (GiB)', quotaInput(user.quotaSizeInBytes), 'Leave empty for unlimited'),
        field('Storage label', h('input', { name: 'storageLabel', value: user.storageLabel ?? '', maxlength: 200 }), 'Folder name used by the storage template; defaults to the user ID'),
        field('New password', h('input', { name: 'password', type: 'password', minlength: 8, autocomplete: 'new-password' }), 'Leave empty to keep the current password; setting one signs the user out everywhere'),
        user.id === this.user.id ? null : checkbox('isAdmin', 'Administrator', user.isAdmin),
      ],
      onSubmit: (data) => {
        const body = {
          name: data.get('name'),
          email: data.get('email'),
          quotaSizeInBytes: parseQuota(data.get('quota')),
          storageLabel: data.get('storageLabel').trim() || null,
        };
        if (data.get('password')) {
          body.password = data.get('password');
          body.shouldChangePassword = true;
        }
        if (user.id !== this.user.id) {
          body.isAdmin = data.has('isAdmin');
        }
        return api(`/admin/users/${user.id}`, { method: 'PUT', body });
      },
    });
    if (saved) {
      await this.showUsers();
    }
  }

  async deleteUser(user) {
    const confirmed = await confirmDialog({
      title: `Delete ${user.name || user.email}?`,
      message: 'Their account, photos, videos and albums will be deleted permanently.',
      confirmLabel: 'Delete user',
      danger: true,
    });
    if (confirmed) {
      await api(`/admin/users/${user.id}`, { method: 'DELETE' });
      await this.showUsers();
    }
  }

  async showLibraries() {
    const [libraries, users, roots] = await Promise.all([api('/libraries'), api('/admin/users'), api('/libraries/roots')]);
    const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });
    const rows = libraries.map((library) =>
      h(
        'tr',
        {},
        h('td', {}, h('strong', {}, library.name), h('p', { class: 'library-paths muted' }, library.importPaths.join('\n'))),
        h('td', {}, library.ownerName),
        h('td', {}, `${plural(library.assetCount, 'item')}${library.offlineCount ? ` · ${library.offlineCount} offline` : ''}`),
        h('td', {}, library.refreshedAt ? dateFormat.format(new Date(library.refreshedAt)) : 'Never'),
        h(
          'td',
          { class: 'row-actions' },
          h('button', { type: 'button', class: 'button small', onclick: async () => { await api(`/libraries/${library.id}/scan`, { method: 'POST' }); } }, 'Scan'),
          h('button', { type: 'button', class: 'button small', onclick: () => this.libraryDialog(users, roots, library) }, 'Edit'),
          h(
            'button',
            {
              type: 'button',
              class: 'button small danger',
              onclick: async () => {
                const confirmed = await confirmDialog({
                  title: `Remove ${library.name}?`,
                  message: 'Its items disappear from the app. The files in the folder are not touched.',
                  confirmLabel: 'Remove library',
                  danger: true,
                });
                if (confirmed) {
                  await api(`/libraries/${library.id}`, { method: 'DELETE' });
                  await this.showLibraries();
                }
              },
            },
            'Remove',
          ),
        ),
      ),
    );
    const create = h('button', { type: 'button', class: 'button primary', onclick: () => this.libraryDialog(users, roots, null) }, '+ New library');
    this.body.replaceChildren(
      h('p', { class: 'muted' }, `Import photos that already sit in a folder on the server (read-only). Allowed folders: ${roots.join(', ') || 'none configured'}.`),
      h('div', { class: 'toolbar' }, create),
      libraries.length ? table(['Library', 'Owner', 'Items', 'Last scan', ''], rows) : h('p', { class: 'muted' }, 'No libraries yet.'),
    );
  }

  async libraryDialog(users, roots, library) {
    const owner = h(
      'select',
      { name: 'ownerId', disabled: Boolean(library) },
      ...users.map((user) => h('option', { value: user.id, selected: library ? library.ownerId === user.id : user.id === this.user.id }, user.name || user.email)),
    );
    const saved = await formDialog({
      title: library ? `Edit ${library.name}` : 'New library',
      submitLabel: library ? 'Save' : 'Create and scan',
      fields: [
        field('Name', h('input', { name: 'name', required: true, value: library?.name ?? '' })),
        field('Owner', owner),
        field('Folders (one per line)', h('textarea', { name: 'importPaths', rows: 3, required: true, placeholder: roots[0] ? `${roots[0]}/photos` : '' }, library?.importPaths.join('\n') ?? ''), `Must be inside ${roots.join(', ')}`),
        field('Exclude (glob patterns, one per line)', h('textarea', { name: 'exclusionPatterns', rows: 2, placeholder: '*/Thumbs/*' }, library?.exclusionPatterns.join('\n') ?? '')),
      ],
      onSubmit: (data) => {
        const lines = (name) => data.get(name).split('\n').map((line) => line.trim()).filter(Boolean);
        const body = {
          name: data.get('name'),
          ownerId: library ? library.ownerId : data.get('ownerId'),
          importPaths: lines('importPaths'),
          exclusionPatterns: lines('exclusionPatterns'),
        };
        return library ? api(`/libraries/${library.id}`, { method: 'PUT', body }) : api('/libraries', { method: 'POST', body });
      },
    });
    if (saved) {
      await this.showLibraries();
    }
  }

  async showJobs() {
    const container = h('div', { class: 'job-list' });
    const queue = h('p', { class: 'muted' });
    this.body.replaceChildren(queue, container);
    const refresh = async () => {
      const status = await api('/admin/jobs');
      queue.textContent = `${status.queued} queued · ${status.active} running`;
      container.replaceChildren(
        ...Object.entries(JOB_LABELS).map(([name, label]) =>
          h(
            'div',
            { class: 'job-card' },
            h('div', {}, h('strong', {}, label), h('p', { class: 'muted' }, `${status.missing[name]} item${status.missing[name] === 1 ? '' : 's'} not processed`)),
            h('span', { class: 'spacer' }),
            h('button', { type: 'button', class: 'button small', onclick: () => this.runJob(name, false, refresh) }, 'Process missing'),
            h('button', { type: 'button', class: 'button small', onclick: () => this.runJob(name, true, refresh) }, 'Reprocess all'),
          ),
        ),
      );
    };
    await refresh();
    this.poll = setInterval(refresh, JOB_POLL_MS);
  }

  async runJob(name, force, refresh) {
    const { queued } = await api(`/admin/jobs/${name}`, { method: 'POST', body: { force } });
    await refresh();
    return queued;
  }

  async showSettings() {
    const [config, storage] = await Promise.all([api('/system-config'), api('/server/storage')]);
    const number = (name, value, min, max) => h('input', { name, type: 'number', value: String(value), min, max, required: true });
    const select = (name, value, options) => h('select', { name }, ...options.map(([optionValue, label]) => h('option', { value: optionValue, selected: optionValue === value }, label)));
    const error = h('p', { class: 'form-error', role: 'alert' });
    const saved = h('span', { class: 'muted' });
    const form = h(
      'form',
      { class: 'settings-form' },
      h('fieldset', {}, h('legend', {}, 'Trash'), checkbox('trashEnabled', 'Keep deleted items in the trash', config.trash.enabled), field('Days before permanent deletion', number('trashDays', config.trash.days, 1, 3650))),
      h(
        'fieldset',
        {},
        h('legend', {}, 'Thumbnails'),
        field('Thumbnail size (px, short side)', number('thumbnailSize', config.image.thumbnailSize, 64, 1024)),
        field('Preview size (px, long side)', number('previewSize', config.image.previewSize, 480, 4096)),
        field('Quality', number('quality', config.image.quality, 30, 100)),
      ),
      h(
        'fieldset',
        {},
        h('legend', {}, 'Video transcoding'),
        field('Transcode', select('transcode', config.ffmpeg.transcode, [['required', 'Only when the browser cannot play the original'], ['all', 'All videos'], ['disabled', 'Never']])),
        field('Target resolution (short side)', select('targetResolution', String(config.ffmpeg.targetResolution), [['480', '480p'], ['720', '720p'], ['1080', '1080p'], ['1440', '1440p'], ['2160', '4K']])),
        field('Quality (CRF, lower is better)', number('crf', config.ffmpeg.crf, 0, 51)),
        field('Preset', select('preset', config.ffmpeg.preset, ['ultrafast', 'superfast', 'veryfast', 'faster', 'fast', 'medium', 'slow', 'slower'].map((preset) => [preset, preset]))),
      ),
      h(
        'fieldset',
        {},
        h('legend', {}, 'Storage template'),
        checkbox('templateEnabled', 'Organize uploaded originals into folders', config.storageTemplate.enabled),
        field(
          'Template',
          h('input', { name: 'template', value: config.storageTemplate.template, required: true }),
          'Variables: {{y}} {{yy}} {{MM}} {{MMM}} {{dd}} {{hh}} {{mm}} {{ss}} {{filename}} {{filetype}} {{assetId}}. Files go under library/<storage label>/. Run "Apply storage template" on the Jobs tab to move existing files.',
        ),
      ),
      h('fieldset', {}, h('legend', {}, 'External libraries'), checkbox('nightlyScan', 'Rescan all libraries every night', config.library.nightlyScan)),
      error,
      h('div', { class: 'toolbar' }, h('button', { type: 'submit', class: 'button primary' }, 'Save'), saved),
    );
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const data = new FormData(form);
      error.textContent = '';
      try {
        await api('/system-config', {
          method: 'PUT',
          body: {
            trash: { enabled: data.has('trashEnabled'), days: Number(data.get('trashDays')) },
            image: { thumbnailSize: Number(data.get('thumbnailSize')), previewSize: Number(data.get('previewSize')), quality: Number(data.get('quality')) },
            ffmpeg: {
              transcode: data.get('transcode'),
              targetResolution: Number(data.get('targetResolution')),
              crf: Number(data.get('crf')),
              preset: data.get('preset'),
            },
            storageTemplate: { enabled: data.has('templateEnabled'), template: data.get('template') },
            library: { nightlyScan: data.has('nightlyScan') },
          },
        });
        saved.textContent = 'Saved';
      } catch (failure) {
        error.textContent = failure.message;
      }
    });
    const disk = h('p', { class: 'muted' }, `Media storage: ${formatBytes(storage.diskUse)} used of ${formatBytes(storage.diskSize)} (${storage.diskUsagePercentage}%)`);
    this.body.replaceChildren(disk, form);
  }

  async showStatistics() {
    const stats = await api('/server/statistics');
    this.body.replaceChildren(
      h('div', { class: 'stat-row' }, statTile('Photos', stats.photos.toLocaleString()), statTile('Videos', stats.videos.toLocaleString()), statTile('Storage', formatBytes(stats.usage))),
      table(
        ['User', 'Photos', 'Videos', 'Usage'],
        stats.usageByUser.map((entry) =>
          h('tr', {}, h('td', {}, entry.userName), h('td', {}, entry.photos.toLocaleString()), h('td', {}, entry.videos.toLocaleString()), h('td', {}, formatBytes(entry.usage))),
        ),
      ),
    );
  }
}
