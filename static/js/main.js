import { UNAUTHORIZED_EVENT, api } from './api.js';
import { h } from './dom.js';
import { features } from './features.js';
import { navigate, route, startRouter } from './router.js';
import { AppShell } from './shell.js';
import { AccountPage } from './views/account.js';
import { AdminPage } from './views/admin.js';
import { AlbumPage, AlbumsPage } from './views/albums.js';
import { renderLogin, renderOnboarding } from './views/auth.js';
import { EditorPage } from './views/editor.js';
import { createLibraryPage, createTrashPage } from './views/pages.js';
import { SearchPage } from './views/search.js';
import { SharePage } from './views/share-page.js';
import { SharingPage } from './views/sharing.js';

const root = document.getElementById('app');
const session = { user: null, isInitialized: false, features };
let shell = null;
let standalonePage = null;

async function loadSession() {
  ({ isInitialized: session.isInitialized } = await api('/server/config'));
  Object.assign(features, await api('/server/features'));
  try {
    session.user = await api('/users/me');
  } catch (error) {
    if (error.status !== 401) {
      throw error;
    }
    session.user = null;
  }
}

function teardown() {
  shell?.destroy();
  shell = null;
  standalonePage?.destroy?.();
  standalonePage = null;
}

function showStandalone(element) {
  teardown();
  root.replaceChildren(element);
}

async function afterLogin() {
  await loadSession();
  navigate('/photos', { replace: true });
}

function afterLogout() {
  teardown();
  session.user = null;
  navigate('/auth/login', { replace: true });
}

async function logout() {
  await api('/auth/logout', { method: 'POST' }).catch(() => {});
  afterLogout();
}

function inShell(key, createPage, { adminOnly = false } = {}) {
  return (_, params) => {
    if (!session.user) {
      navigate(session.isInitialized ? '/auth/login' : '/auth/onboarding', { replace: true });
      return;
    }
    if (adminOnly && !session.user.isAdmin) {
      navigate('/photos', { replace: true });
      return;
    }
    if (!shell) {
      teardown();
      shell = new AppShell({ user: session.user, features: session.features, onLogout: logout });
      root.replaceChildren(shell.element);
      shell.start();
    }
    shell.show(key, createPage, params);
  };
}

route('/auth/login', () => {
  if (!session.isInitialized) {
    return navigate('/auth/onboarding', { replace: true });
  }
  if (session.user) {
    return navigate('/photos', { replace: true });
  }
  showStandalone(renderLogin({ onLoggedIn: afterLogin }));
});

route('/auth/onboarding', () => {
  if (session.isInitialized) {
    return navigate('/auth/login', { replace: true });
  }
  showStandalone(renderOnboarding({ onLoggedIn: afterLogin }));
});

route('/share/:shareKey', ({ shareKey }, params) => {
  if (standalonePage?.shareKey !== shareKey) {
    teardown();
    standalonePage = new SharePage({ shareKey });
    standalonePage.shareKey = shareKey;
    root.replaceChildren(standalonePage.element);
    standalonePage.start();
  } else {
    standalonePage.update(params);
  }
});

route('/photos', inShell('/photos', () => createLibraryPage('photos', session.user)));
route('/favorites', inShell('/favorites', () => createLibraryPage('favorites', session.user)));
route('/archive', inShell('/archive', () => createLibraryPage('archive', session.user)));
route('/trash', inShell('/trash', () => createTrashPage(session.user)));
route('/albums', inShell('/albums', () => new AlbumsPage()));
route('/albums/:albumId', (groups, params) =>
  inShell(`/albums/${groups.albumId}`, () => new AlbumPage({ albumId: groups.albumId, user: session.user }))(groups, params),
);
route('/sharing', inShell('/sharing', () => new SharingPage()));
route('/search', inShell('/search', () => new SearchPage({ user: session.user, features: session.features })));
route('/edit/:sessionId', (groups, params) =>
  inShell(`/edit/${groups.sessionId}`, () => new EditorPage({ sessionId: groups.sessionId }))(groups, params),
);
route('/account', inShell('/account', () => new AccountPage({ user: session.user, onUserChanged: (user) => Object.assign(session.user, user) })));
route('/admin', inShell('/admin', () => new AdminPage({ user: session.user }), { adminOnly: true }));

addEventListener(UNAUTHORIZED_EVENT, () => {
  if (session.user) {
    afterLogout();
  }
});

try {
  await loadSession();
  await startRouter('/photos');
} catch (error) {
  root.replaceChildren(h('main', { class: 'auth-page' }, h('p', { class: 'form-error' }, `Cannot reach the server: ${error.message}`)));
}
