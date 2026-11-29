/* Multivariate ordination: scores (with 2-sigma confidence ellipses) and
 * loadings (origin-anchored arrows for the top features).
 *
 * The ellipse geometry is computed server-side from the same covariance
 * decomposition the desktop's `plot_point_cov` uses; here it is only drawn,
 * as an SVG path so Plotly can rotate it. */

import { num } from '../util.js';
import { AXIS, axisTitle, baseLayout, drawSelectable, imageFormat,
         message, onSelect } from './base.js';

/** Rotated ellipse as an SVG path -- Plotly's shape ellipse has no rotation,
 *  so the outline is sampled and transformed here. */
function ellipsePath(ellipse, steps = 64) {
  const radians = (ellipse.angle * Math.PI) / 180;
  const cos = Math.cos(radians);
  const sin = Math.sin(radians);
  const rx = ellipse.width / 2;
  const ry = ellipse.height / 2;
  const points = [];
  for (let i = 0; i <= steps; i += 1) {
    const theta = (2 * Math.PI * i) / steps;
    const x = rx * Math.cos(theta);
    const y = ry * Math.sin(theta);
    points.push([ellipse.cx + x * cos - y * sin, ellipse.cy + x * sin + y * cos]);
  }
  return `M ${points.map(([x, y]) => `${x},${y}`).join(' L ')} Z`;
}

function scores(surface, payload, context) {
  if (!payload.series || !payload.series.length) {
    message(surface, 'No samples to plot -- check that the metadata assigns biological groups.');
    return;
  }

  const traces = payload.series.map((series) => ({
    type: 'scattergl',
    mode: 'markers',
    name: series.name,
    x: series.x, y: series.y,
    customdata: series.ids,
    marker: { size: 9, color: series.colour, line: { color: '#00000055', width: 1 } },
    text: series.labels.map((label, i) => `<b>${label}</b><br>${series.name}`
      + `<br>${payload.x_label.split(' ')[0]}: ${num(series.x[i], 3)}`
      + `<br>${payload.y_label.split(' ')[0]}: ${num(series.y[i], 3)}`),
    hovertemplate: '%{text}<extra></extra>',
  }));

  // The same click highlight the feature plots get: selecting a sample rings
  // its point, not just names it in the status bar.
  const selected = context.selectedSample;
  let point = null;
  if (selected) {
    for (const series of payload.series) {
      const index = (series.ids || []).indexOf(selected);
      if (index !== -1) { point = { x: series.x[index], y: series.y[index] }; break; }
    }
  }

  const shapes = payload.series
    .filter((series) => series.ellipse)
    .map((series) => ({
      type: 'path',
      path: ellipsePath(series.ellipse),
      fillcolor: series.colour,
      opacity: 0.16,
      line: { color: series.colour, width: 1 },
      layer: 'below',
    }));

  const fresh = !drawSelectable(surface, [payload], () => ({
    traces,
    layout: baseLayout({
      title: payload.title ? { text: payload.title, font: { size: 13 } } : undefined,
      xaxis: { ...AXIS, title: axisTitle(payload.x_label) },
      yaxis: { ...AXIS, title: axisTitle(payload.y_label) },
      shapes,
    }),
    config: imageFormat('ordination'),
    // Sample markers are larger than feature markers, so the disc is too.
  }), point, { size: 14 });

  // Selecting a point here selects an injection/sample, not a feature -- it
  // is named in the status bar rather than driving the feature rail, but it
  // gets the same ring highlight the feature selection gets elsewhere.
  if (fresh) {
    onSelect(surface, (pt) => pt.customdata, (id) => {
      // The series a point belongs to *is* its biological group, so the status
      // bar can name the group without another request.
      const series = payload.series.find((item) => (item.ids || []).includes(id));
      (context.onSelectSample || (() => {}))(id, series && series.name);
    });
  }
}

/** Every feature's loading, cut to the Feature Info table's rows when the
 *  plots are set to those. Kept on the payload per id set. */
function loadingPoints(payload, tableIds) {
  if (payload._points && payload._points.ids === tableIds) return payload._points.list;
  const source = payload.points;
  const list = [];
  if (source) {
    source.ids.forEach((id, i) => {
      const x = source.x[i];
      const y = source.y[i];
      if (x === null || y === null || (tableIds && !tableIds.has(id))) return;
      list.push({ id, x, y, mz: source.mz[i], size: Math.hypot(x, y) });
    });
  } else {
    // A payload from before the full list was sent.
    for (const item of payload.loadings || []) {
      list.push({ ...item, mz: null, size: Math.hypot(item.x, item.y) });
    }
  }
  payload._points = { ids: tableIds, list };
  return list;
}

// Labels sit on the side away from the origin, which is where the
// neighbouring labels are not.
const outward = (point) => `${point.y >= 0 ? 'top' : 'bottom'} ${point.x >= 0 ? 'right' : 'left'}`;

const labelText = (point) => (point.mz !== null && point.mz !== undefined
  ? point.mz.toFixed(2) : point.id);

/** Label text for the labelled points, largest loading first, leaving out
 *  a label that would overlap one already placed: in a tight cluster only
 *  the largest is named, and hovering names the rest. Boxes are estimated
 *  from the plot's size, as Plotly places text only when it draws. */
function placeLabels(points, limit, surface) {
  const width = Math.max(200, (surface.clientWidth || 800) - 100);
  const height = Math.max(200, (surface.clientHeight || 600) - 90);
  // Both axes span -limit..limit, over the plot's width and height.
  const scaleX = width / (2 * limit);
  const scaleY = height / (2 * limit);
  const placed = [];
  return points.map((point) => {
    const text = labelText(point);
    const w = text.length * 5.6 + 4;
    const h = 12;
    const px = point.x * scaleX;
    const py = -point.y * scaleY;
    const box = {
      left: point.x >= 0 ? px + 3 : px - 3 - w, top: point.y >= 0 ? py - 3 - h : py + 3,
    };
    box.right = box.left + w;
    box.bottom = box.top + h;
    const clash = placed.some((other) => box.left < other.right && box.right > other.left
                                         && box.top < other.bottom && box.bottom > other.top);
    if (clash) return '';
    placed.push(box);
    return text;
  });
}

function loadings(surface, payload, context, options) {
  const points = loadingPoints(payload, context.tableIds);
  if (!points.length) {
    message(surface, context.tableIds ? 'None of the table rows have loadings to show.'
                                      : 'No loadings to show.');
    return;
  }
  const count = options.labels || 25;
  const top = [...points].sort((a, b) => b.size - a.size).slice(0, count);
  // A loop, not Math.max(...): spreading a large run's features overflows.
  let extentMax = 0;
  for (const point of points) extentMax = Math.max(extentMax, Math.abs(point.x), Math.abs(point.y));
  const limit = extentMax * 1.15 || 1;
  const hover = (point) => `<b>${point.id}</b>`
    + (point.mz !== null && point.mz !== undefined ? `<br>m/z ${num(point.mz, 4)}` : '')
    + `<br>${payload.x_label.split(' ')[0]}: ${num(point.x, 4)}`
    + `<br>${payload.y_label.split(' ')[0]}: ${num(point.y, 4)}`;

  const traces = [
    // The whole cloud, faint: where the labelled features sit among the rest.
    {
      type: 'scattergl', mode: 'markers',
      x: points.map((point) => point.x), y: points.map((point) => point.y),
      customdata: points.map((point) => point.id),
      text: points.map(hover),
      hovertemplate: '%{text}<extra></extra>',
      marker: { size: 4, color: 'rgba(70,110,160,0.35)' },
      showlegend: false,
    },
    {
      type: 'scatter', mode: 'markers+text',
      x: top.map((point) => point.x), y: top.map((point) => point.y),
      customdata: top.map((point) => point.id),
      text: placeLabels(top, limit, surface),
      hovertext: top.map(hover),
      hovertemplate: '%{hovertext}<extra></extra>',
      textposition: top.map(outward),
      textfont: { size: 9, color: '#333' },
      marker: { size: 6, color: 'steelblue' },
      cliponaxis: false,
      showlegend: false,
    },
  ];

  const flagged = context.flags && context.flags.size
    ? points.filter((point) => context.flags.has(point.id))
      .map((point) => ({ x: point.x, y: point.y, colour: context.flags.get(point.id) }))
    : [];
  const picked = context.selectedFeatures;
  const hits = picked && picked.size ? points.filter((point) => picked.has(point.id)) : [];

  const fresh = !drawSelectable(surface, [payload, points, count, Boolean(options.arrows)], () => ({
    traces,
    layout: baseLayout({
      title: payload.title ? { text: payload.title, font: { size: 13 } } : undefined,
      // Origin-anchored arrows to the labelled features, the desktop's
      // biplot-style annotate(), when asked for.
      annotations: options.arrows ? top.map((point) => ({
        x: point.x, y: point.y, ax: 0, ay: 0,
        xref: 'x', yref: 'y', axref: 'x', ayref: 'y',
        showarrow: true, arrowhead: 2, arrowsize: 0.8, arrowwidth: 1,
        arrowcolor: 'steelblue', text: '',
      })) : [],
      xaxis: { ...AXIS, title: axisTitle(payload.x_label), range: [-limit, limit],
               zeroline: true, zerolinecolor: '#999' },
      yaxis: { ...AXIS, title: axisTitle(payload.y_label), range: [-limit, limit],
               zeroline: true, zerolinecolor: '#999' },
    }),
    config: imageFormat('ordination-loadings'),
  }), hits, { flags: flagged });

  if (fresh) onSelect(surface, (pt) => pt.customdata, context.onSelectFeature);
}

export function ordination(surface, payload, context, options = {}) {
  if (payload.view === 'Loadings') loadings(surface, payload, context, options);
  else scores(surface, payload, context);
}

/** How many loadings points there are to show, for the caption. */
export const loadingCount = (payload, tableIds) => loadingPoints(payload, tableIds).length;
