import { api } from '../api.js';
import { debounce, h } from '../dom.js';
import { navigate, withParam } from '../router.js';
import { ownerActions, pageHeader } from './pages.js';
import { Selection, contentWidth, renderGrid, selectionBar } from './timeline.js';
import { Viewer } from './viewer.js';

const PAGE_SIZE = 250;

const SMART = 'smart';
const METADATA = 'metadata';

export class SearchPage {
  constructor({ user, features }) {
    this.smartAvailable = features.smartSearch;
    this.results = [];
    this.page = 1;
    this.lastQueryKey = null;
    this.selection = new Selection(() => this.onSelectionChange());
    this.bar = selectionBar(this.selection, ownerActions(() => this, 'photos'), () => this.selection.clear());
    this.viewer = new Viewer({
      currentUserId: user.id,
      onClose: () => navigate(withParam('asset', null)),
      onNavigate: (assetId) => navigate(withParam('asset', assetId), { replace: true }),
      getNeighbor: async (assetId, step) => this.results[this.results.findIndex((asset) => asset.id === assetId) + step]?.id ?? null,
      onChange: () => this.run(true),
      onRemoved: () => this.run(true),
    });

    this.queryInput = h('input', { name: 'query', type: 'search' });
    this.modeSelect = h(
      'select',
      { name: 'mode', title: 'Search type' },
      this.smartAvailable ? h('option', { value: SMART }, 'Smart search') : null,
      h('option', { value: METADATA }, 'File name & metadata'),
    );
    this.modeSelect.addEventListener('change', () => this.updatePlaceholder());
    this.makeSelect = h('select', { name: 'make' }, h('option', { value: '' }, 'Any camera'));
    this.typeSelect = h('select', { name: 'type' }, h('option', { value: '' }, 'Photos & videos'), h('option', { value: 'IMAGE' }, 'Photos'), h('option', { value: 'VIDEO' }, 'Videos'));
    this.afterInput = h('input', { name: 'takenAfter', type: 'date', title: 'Taken on or after' });
    this.beforeInput = h('input', { name: 'takenBefore', type: 'date', title: 'Taken before' });
    this.form = h('form', { class: 'search-filters' }, this.queryInput, this.modeSelect, this.makeSelect, this.typeSelect, this.afterInput, this.beforeInput, h('button', { type: 'submit', class: 'button primary' }, 'Search'));
    this.form.addEventListener('submit', (event) => {
      event.preventDefault();
      navigate(`/search?${this.formParams().toString()}`);
    });
    this.summary = h('p', { class: 'muted' });
    this.grid = h('div', { class: 'bucket-grid' });
    this.more = h('button', { type: 'button', class: 'button', hidden: true, onclick: () => this.loadMore() }, 'Load more');
    this.gridWrap = h('div', { class: 'timeline' }, this.grid, h('div', { class: 'load-more' }, this.more));
    this.gridWrap.addEventListener('click', (event) => this.onTileClick(event));
    this.element = h('div', { class: 'timeline-page' }, this.bar.element, h('div', { class: 'page' }, pageHeader('Search'), this.form, this.summary), this.gridWrap, this.viewer.element);
  }

  formParams() {
    const params = new URLSearchParams();
    for (const [name, value] of new FormData(this.form)) {
      if (value) {
        params.set(name === 'query' ? 'q' : name, value);
      }
    }
    return params;
  }

  async start() {
    this.width = contentWidth(this.gridWrap);
    this.resizeObserver = new ResizeObserver(
      debounce(() => {
        this.width = contentWidth(this.gridWrap);
        this.render();
      }, 100),
    );
    this.resizeObserver.observe(this.gridWrap);
    const makes = await api('/search/suggestions?type=camera-make');
    this.makeSelect.append(...makes.map((make) => h('option', { value: make }, make)));
    this.makeSelect.value = new URLSearchParams(location.search).get('make') ?? '';
  }

  destroy() {
    this.resizeObserver?.disconnect();
    this.viewer.hide();
  }

  mode(params = new URLSearchParams(location.search)) {
    const requested = params.get('mode');
    if (requested === METADATA || !this.smartAvailable) {
      return METADATA;
    }
    return requested === SMART || !requested ? SMART : METADATA;
  }

  updatePlaceholder() {
    this.queryInput.placeholder =
      this.modeSelect.value === SMART ? 'Describe what you are looking for, e.g. "dog on a beach"' : 'File name, description, camera…';
  }

  update(params) {
    this.queryInput.value = params.get('q') ?? '';
    this.modeSelect.value = this.mode(params);
    this.updatePlaceholder();
    this.makeSelect.value = params.get('make') ?? '';
    this.typeSelect.value = params.get('type') ?? '';
    this.afterInput.value = params.get('takenAfter') ?? '';
    this.beforeInput.value = params.get('takenBefore') ?? '';
    const queryKey = [this.mode(params), ...['q', 'make', 'type', 'takenAfter', 'takenBefore'].map((name) => params.get(name) ?? '')].join('|');
    if (queryKey !== this.lastQueryKey) {
      this.lastQueryKey = queryKey;
      this.run(false);
    }
    const assetId = params.get('asset');
    if (assetId) {
      this.viewer.show(assetId);
    } else {
      this.viewer.hide();
    }
  }

  searchBody(page) {
    const params = new URLSearchParams(location.search);
    const dayStart = (value) => (value ? new Date(`${value}T00:00:00`).toISOString() : undefined);
    return {
      query: params.get('q') || undefined,
      make: params.get('make') || undefined,
      type: params.get('type') || undefined,
      takenAfter: dayStart(params.get('takenAfter')),
      takenBefore: dayStart(params.get('takenBefore')),
      page,
      size: PAGE_SIZE,
    };
  }

  endpoint() {
    const hasQuery = Boolean(new URLSearchParams(location.search).get('q'));
    return this.mode() === SMART && hasQuery ? '/search/smart' : '/search/metadata';
  }

  async run(keepPages) {
    const pages = keepPages ? this.page : 1;
    const responses = [];
    for (let page = 1; page <= pages; page += 1) {
      responses.push(await api(this.endpoint(), { method: 'POST', body: this.searchBody(page) }));
    }
    this.page = pages;
    this.results = responses.flatMap((response) => response.assets.items);
    this.more.hidden = !responses.at(-1).assets.nextPage;
    this.render();
  }

  async loadMore() {
    this.page += 1;
    const response = await api(this.endpoint(), { method: 'POST', body: this.searchBody(this.page) });
    this.results.push(...response.assets.items);
    this.more.hidden = !response.assets.nextPage;
    this.render();
  }

  render() {
    const count = `${this.results.length}${this.more.hidden ? '' : '+'} result${this.results.length === 1 ? '' : 's'}`;
    this.summary.textContent = this.endpoint() === '/search/smart' ? `${count}, best matches first` : count;
    if (this.width > 0) {
      renderGrid(this.grid, this.results, this.width, this.selection);
    }
  }

  onTileClick(event) {
    const tile = event.target.closest('.tile');
    if (tile && (event.target.closest('[data-select]') || this.selection.size > 0)) {
      event.preventDefault();
      this.selection.toggle(tile.dataset.assetId, this.results.map((asset) => asset.id), event.shiftKey);
    }
  }

  onSelectionChange() {
    this.bar.update();
    this.render();
  }

  async afterBulkChange() {
    this.selection.clear();
    await this.run(true);
  }
}
