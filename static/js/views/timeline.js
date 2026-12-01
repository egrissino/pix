import { api, assetUrls } from '../api.js';
import { debounce, formatDuration, formatMonth, h } from '../dom.js';
import { aspectRatio, estimateHeight, justifiedLayout } from '../layout.js';
import { navigate, withParam } from '../router.js';
import { thumbhashDataUrl } from '../thumbhash.js';
import { Viewer } from './viewer.js';

const NARROW_SCREEN_PX = 600;
const PRELOAD_MARGIN = '1500px 0px';
const REFRESH_DEBOUNCE_MS = 1_000;

export function layoutOptions(width) {
  return width < NARROW_SCREEN_PX ? { targetHeight: 120, gap: 2 } : { targetHeight: 220, gap: 4 };
}

export function contentWidth(element) {
  const style = getComputedStyle(element);
  return element.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
}

export class Selection {
  constructor(onChange) {
    this.ids = new Set();
    this.anchor = null;
    this.onChange = onChange;
  }

  get size() {
    return this.ids.size;
  }

  has(id) {
    return this.ids.has(id);
  }

  toggle(id, orderedIds, extendRange) {
    if (extendRange && this.anchor && orderedIds.includes(this.anchor)) {
      const [from, to] = [orderedIds.indexOf(this.anchor), orderedIds.indexOf(id)].sort((a, b) => a - b);
      for (const rangeId of orderedIds.slice(from, to + 1)) {
        this.ids.add(rangeId);
      }
    } else if (this.ids.has(id)) {
      this.ids.delete(id);
    } else {
      this.ids.add(id);
    }
    this.anchor = id;
    this.onChange();
  }

  clear() {
    this.ids.clear();
    this.anchor = null;
    this.onChange();
  }
}

export function renderTile(asset, box, selection) {
  const selected = selection?.has(asset.id);
  const tile = h(
    'a',
    {
      class: `tile${selected ? ' selected' : ''}`,
      href: withParam('asset', asset.id),
      dataset: { assetId: asset.id },
    },
    asset.hasThumbnail
      ? h('img', { src: assetUrls.thumbnail(asset), alt: '', loading: 'lazy', decoding: 'async' })
      : h('span', { class: 'tile-pending' }, 'Processing…'),
    asset.type === 'VIDEO' ? h('span', { class: 'tile-badge' }, asset.duration ? formatDuration(asset.duration) : '▶') : null,
    asset.livePhotoVideoId ? h('span', { class: 'tile-badge' }, '◉ LIVE') : null,
    asset.isFavorite ? h('span', { class: 'tile-favorite' }, '♥') : null,
    selection ? h('span', { class: 'tile-check', dataset: { select: '1' }, title: 'Select' }, selected ? '✓' : '') : null,
  );
  Object.assign(tile.style, { top: `${box.top}px`, left: `${box.left}px`, width: `${box.width}px`, height: `${box.height}px` });
  const placeholder = thumbhashDataUrl(asset.thumbhash);
  if (placeholder) {
    tile.style.backgroundImage = `url("${placeholder}")`;
  }
  return tile;
}

export function renderGrid(grid, assets, width, selection) {
  const { boxes, height } = justifiedLayout(assets.map(aspectRatio), width, layoutOptions(width));
  grid.style.height = `${height}px`;
  grid.replaceChildren(...assets.map((asset, index) => renderTile(asset, boxes[index], selection)));
}

const DAY_HEADER_HEIGHT = 36;
const dayFormat = new Intl.DateTimeFormat(undefined, { weekday: 'short', month: 'short', day: 'numeric' });

function groupByDay(assets) {
  const days = [];
  for (const asset of assets) {
    const day = asset.localDateTime.slice(0, 10);
    if (days.at(-1)?.day !== day) {
      days.push({ day, assets: [] });
    }
    days.at(-1).assets.push(asset);
  }
  return days;
}

export function renderDayGroups(grid, assets, width, selection) {
  const options = layoutOptions(width);
  const children = [];
  let top = 0;
  for (const { day, assets: dayAssets } of groupByDay(assets)) {
    const header = h('h3', { class: 'day-header' }, dayFormat.format(new Date(`${day}T00:00:00`)));
    header.style.top = `${top}px`;
    children.push(header);
    top += DAY_HEADER_HEIGHT;
    const { boxes, height } = justifiedLayout(dayAssets.map(aspectRatio), width, options);
    dayAssets.forEach((asset, index) => {
      children.push(renderTile(asset, { ...boxes[index], top: boxes[index].top + top }, selection));
    });
    top += height + options.gap * 4;
  }
  grid.style.height = `${Math.max(0, top - options.gap * 4)}px`;
  grid.replaceChildren(...children);
}

export function selectionBar(selection, actions, onClear) {
  const count = h('strong', {});
  const buttons = h('div', { class: 'selection-actions' });
  const bar = h(
    'div',
    { class: 'selection-bar', hidden: true },
    h('button', { type: 'button', class: 'icon-button', title: 'Clear selection', onclick: onClear }, '✕'),
    count,
    h('span', { class: 'spacer' }),
    buttons,
  );
  const update = () => {
    bar.hidden = selection.size === 0;
    count.textContent = `${selection.size} selected`;
    buttons.replaceChildren(
      ...actions.map((action) =>
        h(
          'button',
          {
            type: 'button',
            class: `button${action.danger ? ' danger' : ''}`,
            onclick: async () => {
              const ids = [...selection.ids];
              try {
                await action.run(ids);
              } catch (error) {
                alert(error.message);
              }
            },
          },
          action.label,
        ),
      ),
    );
  };
  return { element: bar, update };
}

export class TimelineView {
  constructor({ query = {}, emptyTitle = 'No photos yet', emptyText = '', actions = [], viewerOptions = {}, header = null }) {
    this.query = query;
    this.buckets = new Map();
    this.selection = new Selection(() => this.onSelectionChange());
    this.bar = selectionBar(this.selection, actions, () => this.selection.clear());
    this.selectable = actions.length > 0;
    this.viewer = new Viewer({
      ...viewerOptions,
      onClose: () => navigate(withParam('asset', null)),
      onNavigate: (assetId) => navigate(withParam('asset', assetId), { replace: true }),
      getNeighbor: (assetId, step) => this.neighbor(assetId, step),
      onChange: () => this.scheduleRefresh(),
      onRemoved: () => this.refresh(),
    });
    this.timeline = h('div', { class: 'timeline' });
    this.emptyState = h('div', { class: 'empty-state', hidden: true }, h('h2', {}, emptyTitle), h('p', { class: 'muted' }, emptyText));
    this.element = h('div', { class: 'timeline-page' }, this.bar.element, header, this.emptyState, this.timeline, this.viewer.element);
    this.scheduleRefresh = debounce(() => this.refresh(), REFRESH_DEBOUNCE_MS);
    this.timeline.addEventListener('click', (event) => this.onTileClick(event));
  }

  queryString(extra = {}) {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries({ ...this.query, ...extra })) {
      if (value !== undefined && value !== null) {
        params.set(key, String(value));
      }
    }
    return params.toString();
  }

  start() {
    this.width = contentWidth(this.timeline);
    this.resizeObserver = new ResizeObserver(
      debounce(() => {
        const width = contentWidth(this.timeline);
        if (width !== this.width && width > 0) {
          this.width = width;
          this.relayoutAll();
        }
      }, 100),
    );
    this.resizeObserver.observe(this.timeline);
    this.visibility = new IntersectionObserver(
      (entries) => entries.filter((entry) => entry.isIntersecting).forEach((entry) => this.loadBucket(entry.target.dataset.bucket)),
      { rootMargin: PRELOAD_MARGIN },
    );
    return this.refresh();
  }

  destroy() {
    this.resizeObserver?.disconnect();
    this.visibility?.disconnect();
    this.viewer.hide();
  }

  update(params) {
    const assetId = params.get('asset');
    if (assetId) {
      this.viewer.show(assetId);
    } else {
      this.viewer.hide();
    }
  }

  onAssetEvent() {
    this.scheduleRefresh();
  }

  orderedIds() {
    return [...this.buckets.values()].flatMap((bucket) => (bucket.assets ?? []).map((asset) => asset.id));
  }

  onTileClick(event) {
    const tile = event.target.closest('.tile');
    if (!tile || !this.selectable) {
      return;
    }
    const clickedCheck = event.target.closest('[data-select]');
    if (clickedCheck || this.selection.size > 0) {
      event.preventDefault();
      this.selection.toggle(tile.dataset.assetId, this.orderedIds(), event.shiftKey);
    }
  }

  onSelectionChange() {
    this.bar.update();
    this.element.classList.toggle('selecting', this.selection.size > 0);
    for (const tile of this.timeline.querySelectorAll('.tile')) {
      const selected = this.selection.has(tile.dataset.assetId);
      tile.classList.toggle('selected', selected);
      const check = tile.querySelector('.tile-check');
      if (check) {
        check.textContent = selected ? '✓' : '';
      }
    }
  }

  async refresh() {
    const summaries = await api(`/timeline/buckets?${this.queryString()}`);
    const seen = new Set();
    let previous = null;
    for (const { timeBucket, count } of summaries) {
      seen.add(timeBucket);
      let bucket = this.buckets.get(timeBucket);
      if (!bucket) {
        bucket = this.createBucket(timeBucket, count);
      } else if (bucket.assets) {
        bucket.count = count;
        bucket.assets = null;
        this.loadBucket(timeBucket);
      } else {
        bucket.count = count;
      }
      if (previous) {
        previous.section.after(bucket.section);
      } else {
        this.timeline.prepend(bucket.section);
      }
      previous = bucket;
    }
    for (const [timeBucket, bucket] of this.buckets) {
      if (!seen.has(timeBucket)) {
        this.visibility.unobserve(bucket.section);
        bucket.section.remove();
        this.buckets.delete(timeBucket);
      }
    }
    this.emptyState.hidden = this.buckets.size > 0;
  }

  createBucket(timeBucket, count) {
    const grid = h('div', { class: 'bucket-grid' });
    const section = h('section', { class: 'bucket', dataset: { bucket: timeBucket } }, h('h2', {}, formatMonth(timeBucket)), grid);
    const bucket = { timeBucket, count, section, grid, assets: null, loading: null };
    grid.style.height = `${estimateHeight(count, this.width, layoutOptions(this.width))}px`;
    this.buckets.set(timeBucket, bucket);
    this.visibility.observe(section);
    return bucket;
  }

  loadBucket(timeBucket) {
    const bucket = this.buckets.get(timeBucket);
    if (!bucket || bucket.assets) {
      return Promise.resolve();
    }
    bucket.loading ??= api(`/timeline/bucket?${this.queryString({ timeBucket })}`)
      .then((assets) => {
        bucket.assets = assets;
        renderDayGroups(bucket.grid, assets, this.width, this.selectable ? this.selection : null);
      })
      .finally(() => {
        bucket.loading = null;
      });
    return bucket.loading;
  }

  relayoutAll() {
    for (const bucket of this.buckets.values()) {
      if (bucket.assets) {
        renderDayGroups(bucket.grid, bucket.assets, this.width, this.selectable ? this.selection : null);
      } else {
        bucket.grid.style.height = `${estimateHeight(bucket.count, this.width, layoutOptions(this.width))}px`;
      }
    }
  }

  async neighbor(assetId, step) {
    const order = [...this.buckets.values()];
    for (let bucketIndex = 0; bucketIndex < order.length; bucketIndex += 1) {
      const assets = order[bucketIndex].assets ?? [];
      const index = assets.findIndex((asset) => asset.id === assetId);
      if (index < 0) {
        continue;
      }
      if (assets[index + step]) {
        return assets[index + step].id;
      }
      for (let next = bucketIndex + step; next >= 0 && next < order.length; next += step) {
        await this.loadBucket(order[next].timeBucket);
        const nextAssets = order[next].assets ?? [];
        if (nextAssets.length) {
          return step > 0 ? nextAssets[0].id : nextAssets.at(-1).id;
        }
      }
      return null;
    }
    return null;
  }

  async afterBulkChange() {
    this.selection.clear();
    await this.refresh();
  }
}
