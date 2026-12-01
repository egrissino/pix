const MIN_RATIO = 0.25;
const MAX_RATIO = 4;

export function aspectRatio(asset) {
  if (!asset.width || !asset.height) {
    return 1;
  }
  return Math.min(MAX_RATIO, Math.max(MIN_RATIO, asset.width / asset.height));
}

export function justifiedLayout(ratios, containerWidth, { targetHeight, gap }) {
  const boxes = new Array(ratios.length);
  let top = 0;
  let row = [];
  let ratioSum = 0;

  const placeRow = (height) => {
    let left = 0;
    for (const index of row) {
      const width = ratios[index] * height;
      boxes[index] = { top, left, width, height };
      left += width + gap;
    }
    top += height + gap;
    row = [];
    ratioSum = 0;
  };

  ratios.forEach((ratio, index) => {
    row.push(index);
    ratioSum += ratio;
    const fittedHeight = (containerWidth - gap * (row.length - 1)) / ratioSum;
    if (fittedHeight <= targetHeight) {
      placeRow(fittedHeight);
    }
  });
  if (row.length > 0) {
    placeRow(Math.min(targetHeight, (containerWidth - gap * (row.length - 1)) / ratioSum));
  }

  return { boxes, height: Math.max(0, top - gap) };
}

export function estimateHeight(count, containerWidth, { targetHeight, gap }) {
  const perRow = Math.max(1, Math.floor(containerWidth / (targetHeight * 1.3)));
  const rows = Math.ceil(count / perRow);
  const estimatedDays = Math.max(1, Math.ceil(count / 8));
  return rows * targetHeight + Math.max(0, rows - 1) * gap + estimatedDays * 36;
}
