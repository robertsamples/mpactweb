/* Shared Plotly configuration and plot-surface plumbing.
 *
 * The desktop draws into a matplotlib canvas with a navigation toolbar
 * (pan/zoom/save) in a strip under every plot. Plotly's floating mode bar is
 * therefore switched off and plots/navbar.js draws that strip instead, and
 * the light plot ground matches the desktop's canvas colour so plots look the
 * same lifted out of either app. */

import { emptyScene } from '../emptyscene.js';

// The desktop draws a transparent figure (facecolor alpha 0) over a Qt page
// whose background is rgba(225,225,225) -- so this exact grey *is* the plot
// background there, and matching it is what makes the plot region read as
// one continuous working surface rather than a white card on a dark page.
export const PLOT_BG = '#e1e1e1';

export const CONFIG = {
  responsive: true,
  displaylogo: false,
  // Plotly's own bar floats over the plot's top-right corner. The desktop
  // puts matplotlib's navigation toolbar in a strip *under* the canvas, so
  // that bar is switched off here and plots/navbar.js draws the real one in
  // the right place, driving the same Plotly APIs.
  displayModeBar: false,
  // Vector export by default -- these plots end up in figures. The heatmap
  // opts out (see `imageFormat`): a few thousand features x tens of columns
  // is hundreds of thousands of SVG rects, which no editor opens happily.
  toImageButtonOptions: { format: 'svg', scale: 2, filename: 'mpact-plot' },
};

/** Per-plot export config: SVG everywhere except raster-heavy plots. */
export function imageFormat(name) {
  const raster = name === 'heatmap' || name === 'samplecorr';
  return {
    toImageButtonOptions: {
      format: raster ? 'png' : 'svg',
      scale: 2,
      filename: `mpact-${name}`,
    },
  };
}

/* matplotlib draws a full box around the axes (all four spines) with ticks
 * pointing outwards, and no gridlines unless the plot explicitly calls
 * `ax.grid()`. Plotly's defaults are the opposite on both counts, so the
 * axis template below restores matplotlib's, and the handful of plots whose
 * desktop counterpart calls `.grid()` opt back in with `gridded()`.
 */
export const AXIS = {
  showline: true,
  mirror: true,
  linecolor: '#3c3c3c',
  linewidth: 1,
  ticks: 'outside',
  tickcolor: '#3c3c3c',
  ticklen: 4,
  showgrid: false,
  zeroline: false,
  automargin: true,
};

/** Axis overrides for the plots the desktop draws with a grid. */
export const gridded = (extra = {}) => ({
  ...AXIS, showgrid: true, gridcolor: '#c4c4c4', ...extra,
});

export function baseLayout(overrides = {}) {
  return {
    // Transparent figure over the page's grey, exactly as the desktop draws
    // it (figure facecolor alpha 0 on a 225-grey page).
    paper_bgcolor: 'rgba(0,0,0,0)',
    plot_bgcolor: 'rgba(0,0,0,0)',
    font: { family: 'Segoe UI, Bahnschrift, system-ui, sans-serif', size: 12, color: '#222' },
    margin: { l: 68, r: 20, t: 20, b: 58 },
    hovermode: 'closest',
    showlegend: true,
    // matplotlib's `ax.legend()` draws the key *inside* the axes, on a
    // translucent white patch with a thin border. Plotly's default parks it
    // outside on the right, which both shrinks the data area and stops the
    // plot reading as the desktop's. Top right is where it starts; once the
    // plot is drawn, `fitLegend` moves it to matplotlib's loc='best' spot.
    legend: {
      x: 0.985, xanchor: 'right', y: 0.985, yanchor: 'top',
      bgcolor: 'rgba(255,255,255,0.8)', bordercolor: '#7a7a7a', borderwidth: 1,
      font: { size: 11 }, itemsizing: 'constant',
    },
    xaxis: { ...AXIS },
    yaxis: { ...AXIS },
    ...overrides,
  };
}

export function axisTitle(text) {
  return { text, font: { size: 13, family: 'Bahnschrift, Segoe UI, sans-serif' } };
}

/** Replace a surface's contents with a centred message. */
export function message(surface, text, kind = '') {
  // purge() releases Plotly's state for this div; the flag reset below makes
  // the next draw() clear the placeholder before re-initialising.
  if (surface._plotly) { try { Plotly.purge(surface); } catch { /* not a plot yet */ } }
  surface.innerHTML = '';
  const node = document.createElement('div');
  node.className = `placeholder ${kind}`;
  // An empty or failed plot gets the run's dinosaur picture above its text;
  // a plot still loading, and the details panel's small plots, do not.
  if (kind !== 'loading' && !surface.closest('.details-rail')) {
    node.classList.add('with-scene');
    node.append(emptyScene('light'));
  }
  node.append(document.createElement('div'));
  node.lastChild.textContent = text;
  surface.append(node);
  surface._plotly = false;
}

/** Resolves once Plotly has loaded (or has definitely failed to).
 *
 *  index.html loads the library with an injected script, which does not hold
 *  up the app's own modules. On a link straight to a plot, the plot's data
 *  can therefore arrive before the 4 MB library has, and drawing at that
 *  moment put "Plot library could not be loaded" on screen for a library
 *  that was a second away. Callers wait on this before their first draw. */
let plotlyWait = null;
export function plotlyReady(timeout = 30000) {
  const settled = () => typeof window.Plotly !== 'undefined' || window.__plotlyFailed;
  if (settled()) return Promise.resolve();
  if (!plotlyWait) {
    plotlyWait = new Promise((resolve) => {
      const started = performance.now();
      const check = () => {
        if (settled() || performance.now() - started > timeout) {
          plotlyWait = null;
          resolve();
        } else {
          setTimeout(check, 80);
        }
      };
      check();
    });
  }
  return plotlyWait;
}

export function ensurePlotly(surface) {
  if (typeof window.Plotly === 'undefined') {
    message(surface,
            'Plot library could not be loaded. If this server is offline, run '
            + 'scripts/fetch_web_vendor.py to vendor Plotly locally.', 'error');
    return false;
  }
  return true;
}

/** Draw (or redraw) a plot into a surface element.
 *
 * The container is only emptied when it does *not* already hold a plot.
 * Wiping it unconditionally would tear out the DOM Plotly still believes it
 * owns, and the following `Plotly.react` would then render nothing -- which
 * is exactly what happened when a selection triggered a redraw. Clearing
 * only on the placeholder-to-plot transition keeps `react`'s in-place
 * diffing (and the user's current zoom) intact.
 *
 * `options.legendRoom: 'top'` lets the plot raise the top of its y axis to
 * clear a space for the key (see `fitLegend`).
 */
export function draw(surface, traces, layout, config = {}, options = {}) {
  if (!ensurePlotly(surface)) return null;
  if (!surface._plotly) surface.innerHTML = '';
  surface._plotly = true;
  const placed = planLegend(surface, layout, config, options);
  surface._homeView = homeView(placed);
  const drawn = Plotly.react(surface, traces, placed, { ...CONFIG, ...config });
  Promise.resolve(drawn).then(() => {
    syncReset(surface);
    watchView(surface);
    fitLegend(surface);
  }).catch(() => { /* the draw itself failed and says so */ });
  return drawn;
}

/** Make Plotly's double-click reset go where Home goes. Plotly keeps the
 *  ranges of the first figure drawn into a div, so without this a double
 *  click after a redraw went back to an earlier plot's view. */
function syncReset(gd) {
  const full = gd._fullLayout;
  if (!full) return;
  for (const [key, view] of Object.entries(gd._homeView || {})) {
    const axis = full[key];
    if (!axis) continue;
    axis._rangeInitial0 = view.range ? view.range[0] : undefined;
    axis._rangeInitial1 = view.range ? view.range[1] : undefined;
  }
}

/** The axis ranges a plot is drawn with, for the navigation bar's Home:
 *  a range the plot sets is its default view, not Plotly's autorange. */
function homeView(layout) {
  const view = {};
  for (const [key, axis] of Object.entries(layout || {})) {
    if (!/^[xy]axis\d*$/.test(key) || !axis) continue;
    view[key] = Array.isArray(axis.range)
      ? { range: axis.range.slice() }
      : { autorange: axis.autorange === 'reversed' ? 'reversed' : true };
  }
  return view;
}

/* Legend placement.
 *
 * matplotlib's `ax.legend()` defaults to loc='best': it tries the key in nine
 * places inside the axes, in a fixed order, and keeps the first one that
 * covers the fewest data points and line segments. The desktop relied on
 * that, and Plotly has no such option, so it is done here after every draw,
 * resize and change of view.
 *
 * A plot drawn with `legendRoom: 'top'` (the volcano) goes one step further
 * when every place covers something: it raises the top of its y axis until
 * the key sits in empty space above the points under it. That only happens
 * in the plot's default view, as drawn and after Home. A zoomed or panned
 * view keeps the ranges the user chose, and only the key moves.
 */

// Gap between the key and the axes frame, as a fraction of the plot area.
const LEGEND_INSET = 0.015;
// matplotlib's search order. Its 'right' and 'center right' are one place.
const LEGEND_SPOTS = [
  ['right', 'top'], ['left', 'top'], ['left', 'bottom'], ['right', 'bottom'],
  ['right', 'middle'], ['left', 'middle'], ['center', 'bottom'], ['center', 'top'],
  ['center', 'middle'],
];
// Clear space kept between a raised key and the highest point under it (px).
const LEGEND_GAP = 4;
// The y axis is never raised to more than this many times its drawn height;
// a key that needs more than that is better left over a few points.
const LEGEND_MAX_GROWTH = 3;

const inUnit = (value) => typeof value === 'number' && value >= 0 && value <= 1;

function legendPosition([across, down]) {
  return {
    x: across === 'left' ? LEGEND_INSET : across === 'right' ? 1 - LEGEND_INSET : 0.5,
    xanchor: across,
    y: down === 'top' ? 1 - LEGEND_INSET : down === 'bottom' ? LEGEND_INSET : 0.5,
    yanchor: down,
  };
}

/** The key's box in plot-area pixels (y down) at one of the spots. */
function legendBox([across, down], width, height, legendWidth, legendHeight) {
  const left = across === 'left' ? LEGEND_INSET * width
    : across === 'right' ? (1 - LEGEND_INSET) * width - legendWidth
      : (width - legendWidth) / 2;
  const top = down === 'top' ? LEGEND_INSET * height
    : down === 'bottom' ? (1 - LEGEND_INSET) * height - legendHeight
      : (height - legendHeight) / 2;
  return { x0: left, x1: left + legendWidth, y0: top, y1: top + legendHeight };
}

function sameRange(a, b) {
  if (!Array.isArray(a) || !Array.isArray(b) || a.length !== 2 || b.length !== 2) return false;
  const tolerance = Math.abs(Number(a[1]) - Number(a[0])) * 1e-6;
  return Math.abs(a[0] - b[0]) <= tolerance && Math.abs(a[1] - b[1]) <= tolerance;
}

/**
 * Decide whether this layout's key is placed automatically, and start it
 * where the same plot last put it.
 *
 * Only a key inside the axes of a single 2D plot is moved. Starting from the
 * last spot (and the last raised y axis, while the drawn range is the same)
 * means a redraw, such as a volcano threshold being dragged, does not flash
 * the key back to the top-right corner before it is fitted again.
 */
function planLegend(surface, layout, config, options) {
  const legend = layout && layout.legend;
  const single = layout && !layout.scene
    && !Object.keys(layout).some((key) => /^[xy]axis\d+$/.test(key));
  if (!legend || layout.showlegend === false || !single
      || !inUnit(legend.x) || !inUnit(legend.y)) {
    surface._legendPlan = null;
    return layout;
  }

  const yaxis = layout.yaxis || {};
  const room = options.legendRoom === 'top' && Array.isArray(yaxis.range) ? 'top' : null;
  const plot = ((config || {}).toImageButtonOptions || {}).filename || '';
  const plan = { plot, room, base: room ? yaxis.range.slice() : null, fitted: null, spot: null };
  const previous = surface._legendPlan;
  let placed = layout;
  if (previous && previous.plot === plot) {
    if (previous.spot !== null) {
      plan.spot = previous.spot;
      placed = { ...placed, legend: { ...legend, ...legendPosition(LEGEND_SPOTS[previous.spot]) } };
    }
    if (room && previous.fitted && sameRange(plan.base, previous.base)) {
      plan.fitted = previous.fitted.slice();
      placed = { ...placed, yaxis: { ...yaxis, range: plan.fitted.slice() } };
    }
  }
  surface._legendPlan = plan;
  return placed;
}

/** Data value to a 0-1 position along an axis showing `range`, or null for an
 *  axis this cannot place points on (dates, categories). */
function unitScale(axis, range) {
  if (!axis || (axis.type !== 'linear' && axis.type !== 'log') || !Array.isArray(range)) return null;
  const start = Number(range[0]);
  const span = Number(range[1]) - start;
  if (!Number.isFinite(start) || !Number.isFinite(span) || span === 0) return null;
  const log = axis.type === 'log';
  return (value) => {
    if (typeof value !== 'number') return NaN;
    return ((log ? (value > 0 ? Math.log10(value) : NaN) : value) - start) / span;
  };
}

/** Every drawn marker and line vertex, in plot-area pixels. Straight-line
 *  shapes count as lines too: the guide lines drawn that way here (volcano
 *  thresholds, the CV cut-off) are axvline / axhline calls on the desktop,
 *  which matplotlib's placement avoids like any other line. `pinned` marks a
 *  line fixed to the frame in y, which no change of y range moves. */
function projectData(gd, toX, toY, width, height) {
  const sets = [];
  const full = gd._fullLayout;
  const logAxes = full.xaxis.type === 'log' || full.yaxis.type === 'log';
  for (const shape of full.shapes || []) {
    if (shape.visible === false || shape.type !== 'line' || logAxes) continue;
    const xref = shape.xref || 'x';
    const yref = shape.yref || 'y';
    if ((xref !== 'x' && xref !== 'paper') || (yref !== 'y' && yref !== 'paper')) continue;
    const across = (value) => (xref === 'paper' ? value : toX(value)) * width;
    const down = (value) => (1 - (yref === 'paper' ? value : toY(value))) * height;
    sets.push({
      px: Float64Array.of(across(shape.x0), across(shape.x1)),
      py: Float64Array.of(down(shape.y0), down(shape.y1)),
      markers: false, lines: true, radius: 1, pinned: yref === 'paper',
    });
  }
  for (const trace of gd._fullData || []) {
    if (trace.visible !== true || (trace.type !== 'scatter' && trace.type !== 'scattergl')) continue;
    if ((trace.xaxis || 'x') !== 'x' || (trace.yaxis || 'y') !== 'y') continue;
    const mode = trace.mode || '';
    const markers = mode.includes('markers');
    const lines = mode.includes('lines');
    const xs = trace.x || [];
    const ys = trace.y || [];
    const count = Math.min(xs.length, ys.length);
    if ((!markers && !lines) || !count) continue;
    const size = trace.marker && typeof trace.marker.size === 'number' ? trace.marker.size : 6;
    const px = new Float64Array(count);
    const py = new Float64Array(count);
    for (let i = 0; i < count; i += 1) {
      px[i] = toX(xs[i]) * width;
      py[i] = (1 - toY(ys[i])) * height;
    }
    sets.push({ px, py, markers, lines, radius: markers ? size / 2 : 1 });
  }
  return sets;
}

/** Cohen-Sutherland region code of a point against a box. */
function outcode(x, y, box) {
  return (x < box.x0 ? 1 : 0) | (x > box.x1 ? 2 : 0) | (y < box.y0 ? 4 : 0) | (y > box.y1 ? 8 : 0);
}

function segmentCrosses(x0, y0, x1, y1, box) {
  let a = outcode(x0, y0, box);
  let b = outcode(x1, y1, box);
  for (let step = 0; step < 8; step += 1) {
    if (!(a | b)) return true;
    if (a & b) return false;
    const out = a || b;
    let x;
    let y;
    if (out & 8) { x = x0 + (x1 - x0) * (box.y1 - y0) / (y1 - y0); y = box.y1; }
    else if (out & 4) { x = x0 + (x1 - x0) * (box.y0 - y0) / (y1 - y0); y = box.y0; }
    else if (out & 2) { y = y0 + (y1 - y0) * (box.x1 - x0) / (x1 - x0); x = box.x1; }
    else { y = y0 + (y1 - y0) * (box.x0 - x0) / (x1 - x0); x = box.x0; }
    if (out === a) { x0 = x; y0 = y; a = outcode(x0, y0, box); }
    else { x1 = x; y1 = y; b = outcode(x1, y1, box); }
  }
  return false;
}

/** matplotlib's badness: markers under the box plus line segments through it. */
function coverage(sets, box) {
  let count = 0;
  for (const set of sets) {
    const { px, py, radius } = set;
    const x0 = box.x0 - radius;
    const x1 = box.x1 + radius;
    const y0 = box.y0 - radius;
    const y1 = box.y1 + radius;
    for (let i = 0; i < px.length; i += 1) {
      const x = px[i];
      const y = py[i];
      if (set.markers && x >= x0 && x <= x1 && y >= y0 && y <= y1) count += 1;
      if (set.lines && i > 0) {
        const xp = px[i - 1];
        const yp = py[i - 1];
        if (Number.isFinite(x) && Number.isFinite(y) && Number.isFinite(xp) && Number.isFinite(yp)
            && segmentCrosses(xp, yp, x, y, box)) count += 1;
      }
    }
  }
  return count;
}

/** How far the top of a linear y axis drawn over `height` px must rise
 *  (as a multiple of its current span) for `box` to clear everything under
 *  it. A point `a` of the span above the bottom lands below the box when
 *  (d - a) / d >= g, where d is the new span and g is the box's bottom edge
 *  (plus the point's radius and a gap) as a fraction of the height. A line
 *  segment counts as its higher end. One pinned to the frame cannot be
 *  cleared by a raise, so it is only reported (`crossed`): a key over a
 *  dotted guide line still beats a key over the data. */
function riseToClear(sets, box, height) {
  let need = 1;
  let crossed = false;
  const lift = (y, g) => {
    const above = 1 - y / height;              // share of the span above the bottom
    if (above > 0) need = Math.max(need, above / (1 - g));
  };
  for (const set of sets) {
    const { px, py, radius } = set;
    const g = (box.y1 + radius + LEGEND_GAP) / height;
    if (g >= 1) return { need: Infinity, crossed };
    const left = box.x0 - radius;
    const right = box.x1 + radius;
    for (let i = 0; i < px.length; i += 1) {
      const x = px[i];
      const y = py[i];
      if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
      if (set.markers && x >= left && x <= right) lift(y, g);
      if (set.lines && i > 0) {
        const xp = px[i - 1];
        const yp = py[i - 1];
        if (!Number.isFinite(xp) || !Number.isFinite(yp)
            || Math.max(x, xp) < left || Math.min(x, xp) > right) continue;
        if (!set.pinned) lift(Math.min(y, yp), g);
        else if (segmentCrosses(xp, yp, x, y, box)) crossed = true;
      }
    }
  }
  return { need, crossed };
}

/**
 * Put the key where it covers the least data, as matplotlib's loc='best'
 * does, raising the y axis first where the plot allows it (see above).
 */
export function fitLegend(gd) {
  const plan = gd && gd._legendPlan;
  const full = gd && gd._fullLayout;
  if (!plan || !gd._plotly || !full || !full._size || !full.legend
      || typeof window.Plotly === 'undefined') return;
  const width = full._size.w;
  const height = full._size.h;
  const legendWidth = full.legend._width;
  const legendHeight = full.legend._height;
  if (!(width > 0 && height > 0 && legendWidth > 0 && legendHeight > 0)) return;
  const { xaxis, yaxis } = full;
  if (!xaxis || !yaxis) return;

  // The default view is fitted from the range the plot was drawn with, so a
  // resize raises it again from there rather than from an earlier raise.
  const home = gd._homeView || {};
  const atHome = Boolean(plan.room && home.xaxis && home.yaxis
    && sameRange(xaxis.range, home.xaxis.range) && sameRange(yaxis.range, home.yaxis.range));
  const growable = atHome && yaxis.type === 'linear' && !(yaxis.autorange);
  const yRange = growable ? plan.base : yaxis.range;
  const toX = unitScale(xaxis, xaxis.range);
  const toY = unitScale(yaxis, yRange);
  if (!toX || !toY) return;

  const sets = projectData(gd, toX, toY, width, height);
  const boxes = LEGEND_SPOTS.map((spot) => legendBox(spot, width, height, legendWidth, legendHeight));
  const scores = boxes.map((box) => coverage(sets, box));
  let best = scores.indexOf(Math.min(...scores));
  let range = yRange;

  if (growable && scores[best] > 0) {
    // The top spot that needs the least raise, preferring one clear of the
    // guide lines.
    let rise = Infinity;
    let crossing = true;
    LEGEND_SPOTS.forEach((spot, i) => {
      if (spot[1] !== 'top') return;
      const { need, crossed } = riseToClear(sets, boxes[i], height);
      if (need > LEGEND_MAX_GROWTH) return;
      if ((crossing && !crossed) || (crossed === crossing && need < rise)) {
        rise = need;
        crossing = crossed;
        best = i;
      }
    });
    if (rise <= LEGEND_MAX_GROWTH) {
      range = [yRange[0], yRange[0] + (yRange[1] - yRange[0]) * rise];
    } else {
      best = scores.indexOf(Math.min(...scores));
    }
  }

  plan.spot = best;
  const position = legendPosition(LEGEND_SPOTS[best]);
  const update = {};
  for (const [key, value] of Object.entries(position)) {
    if (full.legend[key] !== value) update[`legend.${key}`] = value;
  }
  if (growable) {
    plan.fitted = range.slice();
    gd._homeView = { ...home, yaxis: { range: range.slice() } };
    syncReset(gd);
    if (!sameRange(range, yaxis.range)) update['yaxis.range'] = range.slice();
  }
  if (!Object.keys(update).length) return;

  gd._legendBusy = true;
  Promise.resolve(Plotly.relayout(gd, update))
    .catch(() => { /* the plot was replaced meanwhile */ })
    .finally(() => { gd._legendBusy = false; });
}

/** Fit the key again after a zoom, pan, Home or resize. The navigation bar
 *  binds its own listeners, and removes only those, so this one survives. */
function watchView(gd) {
  if (typeof gd.on !== 'function') return;
  if (!gd._legendWatch) {
    gd._legendWatch = (event) => {
      if (gd._legendBusy || !event) return;
      const keys = Object.keys(event);
      if (!keys.some((key) => /^[xy]axis/.test(key) || key === 'autosize'
                              || key === 'width' || key === 'height')) return;
      if (gd._legendFrame) return;
      gd._legendFrame = requestAnimationFrame(() => {
        gd._legendFrame = 0;
        fitLegend(gd);
      });
    };
  }
  gd.removeListener?.('plotly_relayout', gd._legendWatch);
  gd.on('plotly_relayout', gd._legendWatch);
}

/* The selection marker: a bright yellow disc, a little larger than the point
 * it sits on, with a black outline -- the web form of the desktop's
 * `parent.highlight[currplt]` artist. One extra trace holds every selected
 * point, so a multiple selection is the same marker repeated, and moving or
 * extending the selection only ever rewrites this one trace. */
export const HIGHLIGHT = { fill: '#ffe600', outline: '#000000' };

export function highlightTrace(points, size = 10) {
  return {
    type: 'scattergl',
    mode: 'markers',
    x: points.map((point) => point.x),
    y: points.map((point) => point.y),
    marker: { size, color: HIGHLIGHT.fill, opacity: 1,
              line: { color: HIGHLIGHT.outline, width: 1.5 } },
    hoverinfo: 'skip',
    showlegend: false,
    name: 'selection',
  };
}

/** The same marker inside a 3D scene, where scattergl has no meaning. */
export function highlightTrace3d(points, size = 6) {
  return {
    type: 'scatter3d',
    mode: 'markers',
    x: points.map((point) => point.x),
    y: points.map((point) => point.y),
    z: points.map((point) => point.z),
    marker: { size, color: HIGHLIGHT.fill, opacity: 1,
              line: { color: HIGHLIGHT.outline, width: 2 } },
    hoverinfo: 'skip',
    showlegend: false,
    name: 'selection',
  };
}

/**
 * Draw a plot whose only per-selection change is where the highlights sit.
 *
 * `signature` is the list of things the drawn traces depend on (the payload,
 * plus any live control that changes classification). While it is unchanged,
 * changing the selection restyles the single highlight trace in place;
 * building every point's colour and hover text again, and diffing the result
 * through `Plotly.react`, is what made a moved marker cost a full replot.
 *
 * `build()` returns `{traces, layout, config}`, plus `legendRoom` for `draw`,
 * and is called only when a real redraw is needed. `points` is the selected
 * points' coordinates (`{x, y}`,
 * plus `z` in a scene); the highlight is appended by this function, so it is
 * always the trace named 'selection'. `options.flags` is the flagged points,
 * each with its `colour`, drawn the same way in the trace named 'flags'.
 */
export function drawSelectable(surface, signature, build, points, options = {}) {
  const previous = surface._selectionSignature;
  const unchanged = surface._plotly && Array.isArray(previous)
    && previous.length === signature.length
    && previous.every((value, i) => value === signature[i]);

  const placed = (list) => (Array.isArray(list) ? list : list ? [list] : [])
    .filter((point) => point && point.x !== null && point.x !== undefined
                       && point.y !== null && point.y !== undefined
                       && (!options.marker3d || (point.z !== null && point.z !== undefined)));
  const make = options.marker3d ? highlightTrace3d : highlightTrace;
  const marker = make(placed(points), options.size);

  // Flagged features: the same disc, each in its flag's colour, in a trace
  // of their own underneath the selection -- so a feature that is flagged
  // and selected shows as selected, and its flag is back when it is not.
  const flagged = placed(options.flags);
  const flagMarker = make(flagged, options.size);
  flagMarker.name = 'flags';
  flagMarker.marker.color = flagged.map((point) => point.colour);

  if (unchanged) {
    const data = surface.data || [];
    const flagIndex = data.findIndex((trace) => trace.name === 'flags');
    const index = data.findIndex((trace) => trace.name === 'selection');
    if (index !== -1 && flagIndex !== -1) {
      const update = { x: [flagMarker.x, marker.x], y: [flagMarker.y, marker.y],
                       'marker.color': [flagMarker.marker.color, marker.marker.color] };
      if (options.marker3d) update.z = [flagMarker.z, marker.z];
      Plotly.restyle(surface, update, [flagIndex, index]);
      return true;
    }
  }

  const { traces, layout, config, legendRoom } = build();
  traces.push(flagMarker, marker);
  draw(surface, traces, layout, config, { legendRoom });
  surface._selectionSignature = signature;
  return false;
}

/** Wire click-to-select. `resolve(point)` returns the compound id, or null.
 *  `onPick` also gets the mouse event, so a Ctrl- or Shift-click can add to
 *  the selection instead of replacing it. */
export function onSelect(surface, resolve, onPick) {
  if (!surface._plotly || !surface.on) return;
  surface.removeAllListeners?.('plotly_click');
  surface.on('plotly_click', (event) => {
    const point = event.points && event.points[0];
    if (!point) return;
    const id = resolve(point);
    if (id) onPick(id, event.event);
  });
}

/** Range for a quantity with a real zero: the axis starts *at* zero and the
 *  top is padded, which is what the desktop's fixed `set_xlim(0, ...)` /
 *  `set_ylim(0, ...)` calls do, minus their hardcoded ceilings. */
export function originRange(values, pad = 0.05) {
  const bounds = extent(values);
  if (!bounds) return undefined;
  const max = Math.max(bounds.max, 0);
  return [0, max > 0 ? max * (1 + pad) : 1];
}

/** Min and max of the finite numbers in `values`, or null if there are none.
 *
 *  A loop rather than `Math.min(...values)`: spreading passes every point as
 *  an argument, and V8 gives up with a stack overflow well inside the 100,000
 *  features this app is willing to put in a table.
 */
export function extent(values) {
  let min = Infinity;
  let max = -Infinity;
  let seen = false;
  for (const value of values) {
    if (typeof value !== 'number' || !Number.isFinite(value)) continue;
    if (value < min) min = value;
    if (value > max) max = value;
    seen = true;
  }
  return seen ? { min, max } : null;
}

/** Sensible axis padding when a payload gives no explicit range.
 *  The desktop hardcodes several axis ranges (see plotdata/scatter.py); the
 *  web app autoscales instead so nothing is clipped off-screen. */
export function paddedRange(values, pad = 0.04) {
  const bounds = extent(values);
  if (!bounds) return undefined;
  const { min, max } = bounds;
  if (min === max) return [min - 1, max + 1];
  const span = (max - min) * pad;
  return [min - span, max + span];
}
