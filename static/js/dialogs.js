import { api } from './api.js';
import { h } from './dom.js';

function openDialog(title, body, actions, { onClose } = {}) {
  const dialog = h(
    'dialog',
    { class: 'dialog' },
    h('form', { method: 'dialog', class: 'dialog-form' }, h('h2', {}, title), body, h('footer', { class: 'dialog-actions' }, ...actions)),
  );
  dialog.addEventListener('close', () => {
    onClose?.(dialog.returnValue);
    dialog.remove();
  });
  document.body.append(dialog);
  dialog.showModal();
  return dialog;
}

function cancelButton(label = 'Cancel') {
  return h('button', { type: 'button', class: 'button', onclick: (event) => event.target.closest('dialog').close('cancel') }, label);
}

export function confirmDialog({ title, message, confirmLabel = 'Confirm', danger = false }) {
  return new Promise((resolve) => {
    openDialog(
      title,
      h('p', {}, message),
      [cancelButton(), h('button', { type: 'submit', value: 'confirm', class: `button ${danger ? 'danger' : 'primary'}` }, confirmLabel)],
      { onClose: (value) => resolve(value === 'confirm') },
    );
  });
}

export function formDialog({ title, fields, submitLabel = 'Save', onSubmit }) {
  return new Promise((resolve) => {
    const error = h('p', { class: 'form-error', role: 'alert' });
    const submit = h('button', { type: 'submit', value: 'submit', class: 'button primary' }, submitLabel);
    let result = null;
    const dialog = openDialog(title, h('div', { class: 'dialog-fields' }, ...fields, error), [cancelButton(), submit], {
      onClose: () => resolve(result),
    });
    const form = dialog.querySelector('form');
    form.addEventListener('submit', async (event) => {
      if (event.submitter?.value !== 'submit') {
        return;
      }
      event.preventDefault();
      error.textContent = '';
      submit.disabled = true;
      try {
        result = (await onSubmit(new FormData(form))) ?? true;
        dialog.close();
      } catch (failure) {
        error.textContent = failure.message;
      } finally {
        submit.disabled = false;
      }
    });
  });
}

export function field(label, input, hint) {
  return h('label', { class: 'field' }, h('span', {}, label), input, hint ? h('small', { class: 'muted' }, hint) : null);
}

export function checkbox(name, label, checked) {
  return h('label', { class: 'checkbox' }, h('input', { type: 'checkbox', name, checked }), h('span', {}, label));
}

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

export function showLinkDialog(title, url, qrSource = null) {
  const input = h('input', { readonly: true, value: url, class: 'link-input' });
  const copy = h('button', { type: 'button', class: 'button' }, 'Copy');
  copy.addEventListener('click', async () => {
    if (await copyText(url)) {
      copy.textContent = 'Copied';
    } else {
      input.select();
    }
  });
  const body = h('div', { class: 'dialog-fields' }, h('div', { class: 'link-row' }, input, copy), qrSource ? h('img', { class: 'qr-code', src: qrSource, alt: 'QR code for this link' }) : null);
  openDialog(title, body, [cancelButton('Done')]);
  input.select();
}

export function sharedLinkUrl(key) {
  return `${location.origin}/share/${key}`;
}

export async function createSharedLinkDialog({ type, albumId, assetIds }) {
  const link = await formDialog({
    title: type === 'ALBUM' ? 'Share album via link' : `Share ${assetIds.length} item${assetIds.length === 1 ? '' : 's'} via link`,
    submitLabel: 'Create link',
    fields: [
      field('Description', h('input', { name: 'description', maxlength: 2000 })),
      field('Password', h('input', { name: 'password', type: 'password', autocomplete: 'new-password' }), 'Optional'),
      field('Expires', h('input', { name: 'expiresAt', type: 'datetime-local' }), 'Optional'),
      checkbox('allowDownload', 'Allow downloads', true),
      checkbox('showMetadata', 'Show metadata (date, camera, location)', true),
    ],
    onSubmit: (data) =>
      api('/shared-links', {
        method: 'POST',
        body: {
          type,
          albumId,
          assetIds,
          description: data.get('description'),
          password: data.get('password') || null,
          expiresAt: data.get('expiresAt') ? new Date(data.get('expiresAt')).toISOString() : null,
          allowDownload: data.has('allowDownload'),
          showMetadata: data.has('showMetadata'),
        },
      }),
  });
  if (link) {
    showLinkDialog('Link created', sharedLinkUrl(link.key), `/api/shared-links/${link.id}/qr.svg`);
  }
  return link;
}

export async function pickAlbumDialog() {
  const albums = (await api('/albums')).filter((album) => album.role !== 'viewer');
  return new Promise((resolve) => {
    let picked = null;
    const nameInput = h('input', { name: 'albumName', placeholder: 'New album name' });
    const list = h(
      'ul',
      { class: 'pick-list' },
      ...albums.map((album) =>
        h(
          'li',
          {},
          h(
            'button',
            {
              type: 'submit',
              value: 'pick',
              class: 'pick-item',
              onclick: () => {
                picked = { id: album.id };
              },
            },
            h('strong', {}, album.albumName || 'Untitled'),
            h('span', { class: 'muted' }, `${album.assetCount} items`),
          ),
        ),
      ),
    );
    const create = h('button', { type: 'submit', value: 'create', class: 'button primary' }, 'Create');
    create.addEventListener('click', () => {
      picked = { name: nameInput.value.trim() || 'Untitled' };
    });
    openDialog(
      'Add to album',
      h('div', { class: 'dialog-fields' }, h('div', { class: 'link-row' }, nameInput, create), albums.length ? list : h('p', { class: 'muted' }, 'No albums yet.')),
      [cancelButton()],
      { onClose: () => resolve(picked) },
    );
  });
}

export async function addToAlbumFlow(assetIds) {
  const choice = await pickAlbumDialog();
  if (!choice) {
    return null;
  }
  if (choice.name) {
    return api('/albums', { method: 'POST', body: { albumName: choice.name, assetIds } });
  }
  await api(`/albums/${choice.id}/assets`, { method: 'PUT', body: { ids: assetIds } });
  return { id: choice.id };
}
