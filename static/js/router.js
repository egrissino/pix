const routes = [];
let fallbackPath = '/';

export function route(pattern, handler) {
  const source = pattern.replace(/\/:(\w+)/g, '/(?<$1>[^/]+)');
  routes.push({ regex: new RegExp(`^${source}/?$`), handler });
}

export function currentPath() {
  return location.pathname + location.search;
}

export function navigate(path, { replace = false } = {}) {
  if (path !== currentPath()) {
    history[replace ? 'replaceState' : 'pushState'](null, '', path);
  }
  return render();
}

export function withParam(name, value) {
  const params = new URLSearchParams(location.search);
  if (value === null || value === undefined) {
    params.delete(name);
  } else {
    params.set(name, value);
  }
  const query = params.toString();
  return `${location.pathname}${query ? `?${query}` : ''}`;
}

function render() {
  for (const { regex, handler } of routes) {
    const match = location.pathname.match(regex);
    if (match) {
      return handler(match.groups ?? {}, new URLSearchParams(location.search));
    }
  }
  return navigate(fallbackPath, { replace: true });
}

function isInAppLink(event, link) {
  if (!link || event.defaultPrevented || event.button !== 0) {
    return false;
  }
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) {
    return false;
  }
  const href = link.getAttribute('href');
  return href.startsWith('/') && !href.startsWith('/api/') && !link.target && !link.hasAttribute('download');
}

export function startRouter(fallback) {
  fallbackPath = fallback;
  addEventListener('popstate', render);
  document.addEventListener('click', (event) => {
    const link = event.target.closest('a[href]');
    if (isInAppLink(event, link)) {
      event.preventDefault();
      navigate(link.getAttribute('href'));
    }
  });
  return render();
}
