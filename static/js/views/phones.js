import { api } from '../api.js';
import { confirmDialog } from '../dialogs.js';
import { formatBytes, h, plural } from '../dom.js';

const POLL_MS = 3000;
const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });
const shortDate = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' });
const viaLabels = { usb: 'USB', wifi: 'Wi-Fi' };

function isBusy(phone) {
  return phone.status === 'running' || phone.status === 'queued';
}

function phoneTitle(device) {
  return [device.name || 'iPhone', device.model && `(${device.model}, iOS ${device.osVersion})`].filter(Boolean).join(' ');
}

function backupSummary(phone) {
  if (!phone.lastBackupAt) {
    return 'Not backed up yet';
  }
  return `Last backup ${dateFormat.format(new Date(phone.lastBackupAt))} over ${viaLabels[phone.lastBackupVia] ?? phone.lastBackupVia} · ${plural(phone.fileCount, 'file')} in Pix`;
}

function progressText(phone) {
  if (phone.status !== 'running' || !phone.filesTotal) {
    return phone.statusMessage;
  }
  return `${phone.statusMessage}: ${phone.filesDone.toLocaleString()} of ${plural(phone.filesTotal, 'file')} (${formatBytes(phone.bytesDone)} of ${formatBytes(phone.bytesTotal)})`;
}

export class PhonesSection {
  constructor() {
    this.list = h('ul', { class: 'plain-list phone-list' });
    this.found = h('ul', { class: 'plain-list phone-list' });
    this.scanStatus = h('span', { class: 'muted' });
    this.scanButton = h('button', { type: 'button', class: 'button', onclick: () => this.scan() }, 'Scan for phones');
    this.timer = null;
    this.element = h(
      'div',
      {},
      h('p', { class: 'muted' }, 'Back up an iPhone without iCloud or an app. Plug it into the Pix server by USB, scan, and link it. The first backup runs over USB; after that, new photos are copied over Wi-Fi every hour while the phone is on the same network. If photos leave the phone for iCloud before Pix copies them, Pix fetches them from iCloud Photos below.'),
      h('div', { class: 'toolbar' }, this.scanButton, this.scanStatus),
      this.found,
      this.list,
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
    const phones = await api('/phones');
    if (this.destroyed) {
      return;
    }
    this.list.replaceChildren(...(phones.length ? phones.map((phone) => this.renderPhone(phone)) : [h('li', { class: 'muted' }, 'No phones linked.')]));
    if (phones.some(isBusy)) {
      this.timer = setTimeout(() => this.load().catch(() => {}), POLL_MS);
    }
  }

  renderPhone(phone) {
    const busy = isBusy(phone);
    const autoBackup = h('input', { type: 'checkbox', checked: phone.autoBackup });
    autoBackup.addEventListener('change', async () => {
      autoBackup.disabled = true;
      try {
        await api(`/phones/${phone.id}`, { method: 'PUT', body: { autoBackup: autoBackup.checked } });
      } catch (error) {
        autoBackup.checked = !autoBackup.checked;
        this.scanStatus.textContent = error.message;
      } finally {
        autoBackup.disabled = false;
      }
    });
    const progress = phone.status === 'running' && phone.bytesTotal ? h('progress', { max: phone.bytesTotal, value: phone.bytesDone }) : null;
    const message = progressText(phone);
    return h(
      'li',
      { class: 'phone-item' },
      h(
        'div',
        { class: 'phone-text' },
        h('strong', {}, phoneTitle(phone)),
        h('span', { class: 'muted' }, backupSummary(phone)),
        message ? h('span', { class: phone.status === 'failed' ? 'phone-status failed' : 'phone-status' }, message) : null,
        phone.gapSince ? h('span', { class: 'phone-status failed' }, `Some photos taken since ${shortDate.format(new Date(phone.gapSince))} left the phone for iCloud before Pix copied them. They are filled in from iCloud Photos below.`) : null,
        progress,
        h('label', { class: 'checkbox' }, autoBackup, h('span', {}, 'Back up new photos over Wi-Fi automatically')),
      ),
      h('button', { type: 'button', class: 'button small primary', disabled: busy, onclick: () => this.backup(phone) }, busy ? 'Backing up…' : 'Back up now'),
      h('button', { type: 'button', class: 'button small danger', disabled: busy, onclick: () => this.unlink(phone) }, 'Remove'),
    );
  }

  async backup(phone) {
    try {
      await api(`/phones/${phone.id}/backup`, { method: 'POST', body: { via: 'auto' } });
    } catch (error) {
      this.scanStatus.textContent = error.message;
    }
    await this.load();
  }

  async unlink(phone) {
    const confirmed = await confirmDialog({
      title: `Remove ${phone.name || 'this phone'}?`,
      message: 'Pix stops backing it up and forgets its pairing. Photos already copied stay in Pix.',
      confirmLabel: 'Remove',
      danger: true,
    });
    if (!confirmed) {
      return;
    }
    try {
      await api(`/phones/${phone.id}`, { method: 'DELETE' });
    } catch (error) {
      this.scanStatus.textContent = error.message;
    }
    await this.load();
  }

  async scan() {
    this.scanButton.disabled = true;
    this.scanStatus.textContent = 'Looking for phones on USB and Wi-Fi…';
    this.found.replaceChildren();
    try {
      const { devices, problems } = await api('/phones/discover');
      this.scanStatus.textContent = devices.length ? '' : 'No phones found. Plug the phone into the server by USB and unlock it.';
      this.found.replaceChildren(
        ...devices.map((device) => this.renderFound(device)),
        ...problems.map((problem) => h('li', { class: 'phone-status failed' }, problem)),
      );
    } catch (error) {
      this.scanStatus.textContent = error.message;
    } finally {
      this.scanButton.disabled = false;
    }
  }

  renderFound(device) {
    const status = h('span', { class: 'muted' }, device.connection === 'usb' ? 'Connected by USB' : 'Reachable over Wi-Fi');
    const action = device.phoneId
      ? h('span', { class: 'muted' }, 'Linked')
      : h('button', { type: 'button', class: 'button small primary', onclick: () => this.link(device, status, action) }, 'Link');
    return h('li', { class: 'phone-item' }, h('div', { class: 'phone-text' }, h('strong', {}, phoneTitle(device)), status), action);
  }

  async link(device, status, button) {
    button.disabled = true;
    status.textContent = 'Unlock the phone and tap Trust if it asks…';
    try {
      const phone = await api('/phones', { method: 'POST', body: { udid: device.udid } });
      status.textContent = 'Linked. Starting the first backup over USB…';
      button.remove();
      await api(`/phones/${phone.id}/backup`, { method: 'POST', body: { via: 'usb' } });
      await this.load();
    } catch (error) {
      status.textContent = error.message;
      button.disabled = false;
    }
  }
}
