import { api } from '../api.js';
import { confirmDialog } from '../dialogs.js';
import { h } from '../dom.js';
import { navigate } from '../router.js';

const POLL_MS = 2000;
const NOVNC_RFB = '/api/photoc/novnc/core/rfb.js';

function vncUrl(sessionId) {
  const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
  return `${scheme}://${location.host}/api/photoc/sessions/${sessionId}/vnc`;
}

export class EditorPage {
  constructor({ sessionId }) {
    this.sessionId = sessionId;
    this.rfb = null;
    this.timer = null;
    this.finishing = false;
    this.title = h('strong', { class: 'editor-title' }, 'PhotoC');
    this.status = h('span', { class: 'muted editor-status' }, 'Starting PhotoC…');
    this.screen = h('div', { class: 'editor-screen' });
    this.newTabButton = h('button', { type: 'button', class: 'button small', onclick: () => this.openInNewTab() }, 'Open in new tab');
    this.showHereButton = h('button', { type: 'button', class: 'button small', hidden: true, onclick: () => this.connect() }, 'Show here');
    this.doneButton = h('button', { type: 'button', class: 'button small primary', onclick: () => this.finish() }, 'Done – import edits');
    this.discardButton = h('button', { type: 'button', class: 'button small danger', onclick: () => this.discard() }, 'Discard');
    this.element = h(
      'div',
      { class: 'editor-page' },
      h(
        'div',
        { class: 'editor-bar' },
        h('div', { class: 'editor-heading' }, this.title, this.status),
        h('div', { class: 'toolbar' }, this.showHereButton, this.newTabButton, this.doneButton, this.discardButton),
      ),
      this.screen,
      h('p', { class: 'muted editor-hint' }, 'In PhotoC, use File › Save As or Export and save a JPEG, PNG, TIFF or WebP into the folder PhotoC opens in. When you press Done, each new image is added to Pix next to the original; the original is never changed.'),
    );
  }

  async start() {
    let session;
    try {
      session = await api(`/photoc/sessions/${this.sessionId}`);
    } catch (error) {
      this.status.textContent = error.message;
      this.setButtons(false);
      return;
    }
    this.title.textContent = `PhotoC · ${session.fileName}`;
    if (session.status !== 'running') {
      this.showEnded(session);
      return;
    }
    await this.connect();
    this.poll();
  }

  destroy() {
    this.destroyed = true;
    clearTimeout(this.timer);
    this.disconnect();
  }

  setButtons(running) {
    for (const button of [this.newTabButton, this.doneButton, this.discardButton]) {
      button.disabled = !running;
    }
  }

  async connect() {
    this.disconnect();
    this.showHereButton.hidden = true;
    this.status.textContent = 'Connecting…';
    let RFB;
    try {
      ({ default: RFB } = await import(NOVNC_RFB));
    } catch {
      this.status.textContent = 'Could not load the PhotoC viewer. Is the PhotoC service running?';
      return;
    }
    if (this.destroyed) {
      return;
    }
    this.screen.replaceChildren();
    const rfb = new RFB(this.screen, vncUrl(this.sessionId), { wsProtocols: ['binary'] });
    rfb.resizeSession = true;
    rfb.scaleViewport = false;
    rfb.focusOnClick = true;
    rfb.addEventListener('connect', () => {
      this.status.textContent = 'Editing. Changes stay in PhotoC until you save or export.';
      rfb.focus();
    });
    rfb.addEventListener('disconnect', () => {
      if (this.rfb === rfb) {
        this.rfb = null;
        this.checkSession();
      }
    });
    this.rfb = rfb;
  }

  disconnect() {
    const rfb = this.rfb;
    this.rfb = null;
    if (rfb) {
      try {
        rfb.disconnect();
      } catch {
        return;
      }
    }
  }

  openInNewTab() {
    this.disconnect();
    window.open(`/edit/${this.sessionId}`, '_blank', 'noopener');
    this.screen.replaceChildren(h('p', { class: 'muted editor-away' }, 'PhotoC is open in another tab.'));
    this.status.textContent = 'Open in another tab';
    this.showHereButton.hidden = false;
  }

  poll() {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.checkSession().finally(() => !this.destroyed && this.poll()), POLL_MS * 5);
  }

  async checkSession() {
    if (this.destroyed || this.finishing) {
      return;
    }
    let session;
    try {
      session = await api(`/photoc/sessions/${this.sessionId}`);
    } catch {
      return;
    }
    if (session.status !== 'running') {
      this.disconnect();
      this.showEnded(session);
    } else if (session.editorOpen === false) {
      this.status.textContent = 'PhotoC was closed. Importing your edits…';
      await this.finish(true);
    } else if (!this.rfb && this.showHereButton.hidden) {
      this.status.textContent = 'Disconnected.';
      this.showHereButton.hidden = false;
    }
  }

  async finish(automatic = false) {
    if (this.finishing) {
      return;
    }
    this.finishing = true;
    this.setButtons(false);
    this.disconnect();
    this.screen.replaceChildren(h('p', { class: 'muted editor-away' }, 'Importing edited photos…'));
    try {
      await api(`/photoc/sessions/${this.sessionId}/finish`, { method: 'POST' });
    } catch (error) {
      if (!automatic) {
        this.status.textContent = error.message;
      }
    }
    await this.waitForImport();
  }

  async waitForImport() {
    while (!this.destroyed) {
      const session = await api(`/photoc/sessions/${this.sessionId}`).catch(() => null);
      if (session && session.status !== 'running' && session.status !== 'importing') {
        this.showEnded(session);
        return;
      }
      await new Promise((resolve) => setTimeout(resolve, POLL_MS));
    }
  }

  showEnded(session) {
    clearTimeout(this.timer);
    this.setButtons(false);
    this.showHereButton.hidden = true;
    this.status.textContent = session.statusMessage || 'This editing session has ended.';
    this.screen.replaceChildren(
      h(
        'div',
        { class: 'editor-away' },
        h('p', {}, session.statusMessage || 'This editing session has ended.'),
        h('a', { class: 'button primary', href: '/photos' }, 'Back to photos'),
      ),
    );
  }

  async discard() {
    const confirmed = await confirmDialog({
      title: 'Discard this editing session?',
      message: 'PhotoC closes and anything not yet imported into Pix is lost. The original photo is not affected.',
      confirmLabel: 'Discard',
      danger: true,
    });
    if (!confirmed) {
      return;
    }
    this.finishing = true;
    this.disconnect();
    try {
      await api(`/photoc/sessions/${this.sessionId}`, { method: 'DELETE' });
    } catch (error) {
      this.status.textContent = error.message;
      this.finishing = false;
      return;
    }
    navigate('/photos');
  }
}
