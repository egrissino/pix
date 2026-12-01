import { api } from '../api.js';
import { h } from '../dom.js';

function field(label, input) {
  return h('label', { class: 'field' }, h('span', {}, label), input);
}

function authCard(title, subtitle, fields, submitLabel, onSubmit) {
  const error = h('p', { class: 'form-error', role: 'alert' });
  const submit = h('button', { type: 'submit', class: 'button primary' }, submitLabel);
  const form = h(
    'form',
    { class: 'auth-card' },
    h('header', { class: 'auth-brand' }, h('img', { src: '/icon-192.png', alt: '', width: 48, height: 48 }), h('h1', {}, title)),
    subtitle ? h('p', { class: 'muted' }, subtitle) : null,
    ...fields,
    error,
    submit,
  );
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    error.textContent = '';
    submit.disabled = true;
    try {
      await onSubmit(new FormData(form));
    } catch (failure) {
      error.textContent = failure.message;
    } finally {
      submit.disabled = false;
    }
  });
  return h('main', { class: 'auth-page' }, form);
}

async function login(email, password) {
  await api('/auth/login', { method: 'POST', body: { email, password } });
}

export function renderLogin({ onLoggedIn }) {
  return authCard(
    'Pix',
    null,
    [
      field('Email', h('input', { name: 'email', type: 'email', autocomplete: 'email', required: true, autofocus: true })),
      field('Password', h('input', { name: 'password', type: 'password', autocomplete: 'current-password', required: true })),
    ],
    'Log in',
    async (data) => {
      await login(data.get('email'), data.get('password'));
      await onLoggedIn();
    },
  );
}

export function renderOnboarding({ onLoggedIn }) {
  return authCard(
    'Welcome to Pix',
    'Create the admin account for this server.',
    [
      field('Name', h('input', { name: 'name', autocomplete: 'name', required: true, autofocus: true })),
      field('Email', h('input', { name: 'email', type: 'email', autocomplete: 'email', required: true })),
      field('Password', h('input', { name: 'password', type: 'password', autocomplete: 'new-password', minlength: 8, required: true })),
      field('Confirm password', h('input', { name: 'confirm', type: 'password', autocomplete: 'new-password', required: true })),
    ],
    'Create admin account',
    async (data) => {
      if (data.get('password') !== data.get('confirm')) {
        throw new Error('Passwords do not match');
      }
      await api('/auth/admin-sign-up', {
        method: 'POST',
        body: { name: data.get('name'), email: data.get('email'), password: data.get('password') },
      });
      await login(data.get('email'), data.get('password'));
      await onLoggedIn();
    },
  );
}
