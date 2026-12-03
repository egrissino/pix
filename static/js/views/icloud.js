import { api } from '../api.js';
import { confirmDialog, field } from '../dialogs.js';
import { h, plural } from '../dom.js';

const POLL_MS = 3000;
const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });

function isBusy(account) {
  return account?.status === 'running' || account?.status === 'queued';
}

function syncSummary(account) {
  const parts = [account.fullDownloadDone ? 'Full download done' : account.fullDownloadResumable ? 'Full download stopped part way' : 'Full download not done yet'];
  if (account.lastSyncAt) {
    parts.push(`last sync ${dateFormat.format(new Date(account.lastSyncAt))}`);
  }
  return parts.join(' · ');
}

function progressText(account) {
  if (account.status !== 'running') {
    return account.statusMessage;
  }
  const total = account.filesTotal ? ` from about ${plural(account.filesTotal, 'photo and video', 'photos and videos')}` : '';
  return `${account.statusMessage}: ${plural(account.filesDone, 'file')} copied${total}`;
}

export class ICloudSection {
  constructor() {
    this.body = h('div', {});
    this.status = h('span', { class: 'muted' });
    this.timer = null;
    this.signingInAgain = false;
    this.element = h(
      'div',
      {},
      h('p', { class: 'muted' }, 'Copy the whole iCloud photo library once, and fill in photos that left a linked phone for iCloud before Pix could copy them. Pix keeps a sign-in for this account only; your Apple ID password is never stored.'),
      this.body,
      h('div', { class: 'toolbar' }, this.status),
    );
  }

  async start() {
    await this.load();
  }

  destroy() {
    clearTimeout(this.timer);
    this.timer = null;
    this.destroyed = true;
  }

  async load() {
    clearTimeout(this.timer);
    const account = await api('/icloud');
    if (this.destroyed) {
      return;
    }
    this.render(account);
    if (isBusy(account)) {
      this.timer = setTimeout(() => this.load().catch(() => {}), POLL_MS);
    }
  }

  render(account) {
    const showingCode = this.codeForm?.isConnected;
    if (account?.authState !== 'needs-code' || this.signingInAgain) {
      this.codeForm = null;
    }
    if (!account || account.authState === 'signed-out' || this.signingInAgain) {
      this.body.replaceChildren(...(account ? [this.renderAccount(account, false)] : []), this.renderSignIn(account));
    } else if (account.authState === 'needs-code') {
      if (!showingCode || !this.codeForm) {
        this.codeForm = this.renderCode(account);
        this.body.replaceChildren(this.codeForm);
      }
    } else {
      this.body.replaceChildren(this.renderAccount(account, true));
    }
  }

  async run(action) {
    this.status.textContent = '';
    try {
      const account = await action();
      this.signingInAgain = false;
      if (account !== undefined) {
        this.render(account);
      }
    } catch (error) {
      this.status.textContent = error.message;
    }
    await this.load();
  }

  renderSignIn(account) {
    const appleId = h('input', { name: 'appleId', type: 'email', required: true, autocomplete: 'username', value: account?.appleId ?? '' });
    const password = h('input', { name: 'password', type: 'password', required: true, autocomplete: 'current-password' });
    const submit = h('button', { type: 'submit', class: 'button primary' }, account ? 'Sign in again' : 'Sign in to iCloud');
    const form = h(
      'form',
      { class: 'settings-form' },
      field('Apple ID', appleId),
      field('Password', password, 'Apple then sends a code to your iPhone or other Apple devices.'),
      h('div', { class: 'toolbar' }, submit),
    );
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      submit.disabled = true;
      this.status.textContent = 'Signing in to iCloud…';
      await this.run(() => api('/icloud/sign-in', { method: 'POST', body: { appleId: appleId.value, password: password.value } }));
      submit.disabled = false;
    });
    return form;
  }

  renderCode(account) {
    const code = h('input', { name: 'code', inputmode: 'numeric', autocomplete: 'one-time-code', pattern: '[0-9]{6}', maxlength: 6, required: true });
    const submit = h('button', { type: 'submit', class: 'button primary' }, 'Verify');
    const restart = isBusy(account)
      ? h('button', { type: 'button', class: 'button', onclick: () => this.run(() => api('/icloud/sync', { method: 'DELETE' })) }, 'Stop download')
      : h('button', { type: 'button', class: 'button', onclick: () => {
          this.signingInAgain = true;
          this.render(account);
        } }, 'Start over');
    const form = h(
      'form',
      { class: 'settings-form' },
      field(
        `Code for ${account.appleId}`,
        code,
        isBusy(account)
          ? 'Apple asked for a new code while downloading. Enter the six-digit code shown on your iPhone or other Apple device; the download continues afterwards.'
          : 'Enter the six-digit code shown on your iPhone or other Apple device.',
      ),
      h('div', { class: 'toolbar' }, submit, restart),
    );
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      submit.disabled = true;
      this.status.textContent = 'Checking the code…';
      this.codeForm = null;
      await this.run(() => api('/icloud/code', { method: 'POST', body: { code: code.value } }));
      submit.disabled = false;
    });
    return form;
  }

  renderAccount(account, signedIn) {
    const busy = isBusy(account);
    const message = progressText(account);
    const progress = account.status === 'running' && account.filesTotal ? h('progress', { max: account.filesTotal, value: Math.min(account.filesDone, account.filesTotal) }) : null;
    const fullLabel = account.fullDownloadDone ? 'Download everything again' : account.fullDownloadResumable ? 'Continue full download' : 'Download everything';
    const actions = signedIn
      ? [
          busy
            ? h('button', { type: 'button', class: 'button small', onclick: () => this.run(() => api('/icloud/sync', { method: 'DELETE' })) }, 'Stop')
            : h('button', { type: 'button', class: 'button small primary', onclick: () => this.run(() => api('/icloud/sync', { method: 'POST', body: { mode: 'full' } })) }, fullLabel),
          h('button', { type: 'button', class: 'button small', disabled: busy, onclick: () => this.run(() => api('/icloud/sync', { method: 'POST', body: { mode: 'catch-up' } })) }, 'Fetch recent photos'),
        ]
      : [];
    return h(
      'div',
      { class: 'phone-item icloud-account' },
      h(
        'div',
        { class: 'phone-text' },
        h('strong', {}, `iCloud Photos · ${account.appleId}`),
        h('span', { class: 'muted' }, signedIn ? syncSummary(account) : 'Signed out. Sign in again to keep downloading.'),
        message ? h('span', { class: account.status === 'failed' ? 'phone-status failed' : 'phone-status' }, message) : null,
        progress,
      ),
      h(
        'div',
        { class: 'toolbar' },
        ...actions,
        h('button', { type: 'button', class: 'button small danger', onclick: () => this.unlink(account) }, 'Remove'),
      ),
    );
  }

  async unlink(account) {
    const confirmed = await confirmDialog({
      title: `Remove iCloud for ${account.appleId}?`,
      message: 'Pix signs out of iCloud and stops downloading. Photos already copied stay in Pix.',
      confirmLabel: 'Remove',
      danger: true,
    });
    if (confirmed) {
      await this.run(() => api('/icloud', { method: 'DELETE' }).then(() => null));
    }
  }
}
