import { api } from '../api.js';
import { confirmDialog, field, formDialog, showLinkDialog } from '../dialogs.js';
import { h } from '../dom.js';
import { pageHeader } from './pages.js';
import { ICloudSection } from './icloud.js';
import { PhonesSection } from './phones.js';

const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });

function section(title, ...children) {
  return h('section', { class: 'settings-section' }, h('h2', {}, title), ...children);
}

function inlineForm(fields, submitLabel, onSubmit) {
  const status = h('span', { class: 'muted' });
  const form = h('form', { class: 'settings-form' }, ...fields, h('div', { class: 'toolbar' }, h('button', { type: 'submit', class: 'button primary' }, submitLabel), status));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    status.textContent = '';
    try {
      await onSubmit(new FormData(form));
      status.textContent = 'Saved';
      form.reset();
    } catch (error) {
      status.textContent = error.message;
    }
  });
  return form;
}

export class AccountPage {
  constructor({ user, onUserChanged }) {
    this.user = user;
    this.onUserChanged = onUserChanged;
    this.keys = h('ul', { class: 'plain-list' });
    this.sessions = h('ul', { class: 'plain-list' });
    this.phones = new PhonesSection();
    this.icloud = new ICloudSection();
    const profile = inlineForm([field('Name', h('input', { name: 'name', value: user.name, required: true }))], 'Save', async (data) => {
      const updated = await api('/users/me', { method: 'PUT', body: { name: data.get('name') } });
      this.onUserChanged(updated);
    });
    const password = inlineForm(
      [
        field('Current password', h('input', { name: 'password', type: 'password', required: true, autocomplete: 'current-password' })),
        field('New password', h('input', { name: 'newPassword', type: 'password', minlength: 8, required: true, autocomplete: 'new-password' })),
      ],
      'Change password',
      (data) => api('/auth/change-password', { method: 'POST', body: { password: data.get('password'), newPassword: data.get('newPassword') } }),
    );
    const newKey = h('button', { type: 'button', class: 'button', onclick: () => this.createKey() }, '+ New API key');
    this.element = h(
      'div',
      { class: 'page narrow' },
      pageHeader('Account'),
      h('p', { class: 'muted' }, user.email),
      section('Profile', profile),
      section('Password', password, h('p', { class: 'muted' }, 'Changing your password signs out your other devices.')),
      section('Phone backup', this.phones.element),
      section('iCloud Photos', this.icloud.element),
      section('API keys', h('div', { class: 'toolbar' }, newKey), this.keys),
      section('Devices', this.sessions),
    );
  }

  async start() {
    await Promise.all([this.loadKeys(), this.loadSessions(), this.phones.start(), this.icloud.start()]);
  }

  destroy() {
    this.phones.destroy();
    this.icloud.destroy();
  }

  async loadKeys() {
    const keys = await api('/api-keys');
    this.keys.replaceChildren(
      ...(keys.length
        ? keys.map((key) =>
            h(
              'li',
              {},
              h('span', {}, key.name),
              h('span', { class: 'muted' }, `created ${dateFormat.format(new Date(key.createdAt))}`),
              h(
                'button',
                {
                  type: 'button',
                  class: 'button small danger',
                  onclick: async () => {
                    if (await confirmDialog({ title: 'Delete API key?', message: 'Apps using this key will stop working.', confirmLabel: 'Delete', danger: true })) {
                      await api(`/api-keys/${key.id}`, { method: 'DELETE' });
                      await this.loadKeys();
                    }
                  },
                },
                'Delete',
              ),
            ),
          )
        : [h('li', { class: 'muted' }, 'No API keys.')]),
    );
  }

  async createKey() {
    const created = await formDialog({
      title: 'New API key',
      submitLabel: 'Create',
      fields: [field('Name', h('input', { name: 'name', required: true, value: 'API Key' }))],
      onSubmit: (data) => api('/api-keys', { method: 'POST', body: { name: data.get('name') } }),
    });
    if (created) {
      showLinkDialog('Copy your API key now — it will not be shown again', created.secret);
      await this.loadKeys();
    }
  }

  async loadSessions() {
    const sessions = await api('/sessions');
    this.sessions.replaceChildren(
      ...sessions.map((session) =>
        h(
          'li',
          {},
          h('span', { class: 'session-device', title: session.deviceType }, session.deviceType || 'Unknown device'),
          h('span', { class: 'muted' }, session.current ? 'This device' : `signed in ${dateFormat.format(new Date(session.createdAt))}`),
          session.current
            ? null
            : h(
                'button',
                {
                  type: 'button',
                  class: 'button small',
                  onclick: async () => {
                    await api(`/sessions/${session.id}`, { method: 'DELETE' });
                    await this.loadSessions();
                  },
                },
                'Sign out',
              ),
        ),
      ),
    );
  }
}
