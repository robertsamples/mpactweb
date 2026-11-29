/* Feature scatter plots: m/z vs RT, mass defect, the Data Review quality
 * view, and the 3D fold-change plot.
 *
 * Points carry a per-point alpha computed server-side from each feature's
 * log max abundance -- the same abundance-tied opacity the desktop bakes
 * into its RGBA arrays -- so a faint point really is a low-abundance
 * feature in both apps. */

import { rgba, num } from '../util.js';
import { vectorAnnotations } from '../analogues.js';
import { AXIS, axisTitle, baseLayout, drawSelectable, gridded, imageFormat,
         message, onSelect, originRange, paddedRange } from './base.js';

function hoverText(series, index, fields) {
  const parts = [`<b>${series.ids[index]}</b>`];
  for (const [label, values, digits] of fields) {
    const value = values && values[index];
    if (value !== null && value !== undefined) parts.push(`${label}: ${num(value, digits)}`);
  }
  return parts.join('<br>');
}

function scatterTraces(payload, fields) {
  return payload.series
    .filter((series) => series.count > 0)
    .map((series) => ({
      type: 'scattergl',
      mode: 'markers',
      name: `${series.name} (${series.count})`,
      x: series.x,
      y: series.y,
      customdata: series.ids,
      marker: {
        size: 6,
        // Per-point colour so each keeps its own abundance-derived alpha;
        // when the payload has no alpha array (the quality view), fall back
        // to the desktop's flat 0.5.
        color: series.ids.map((_, i) =>
          rgba(series.colour, series.alpha ? series.alpha[i] : 0.5)),
        line: { width: 0 },
      },
      text: series.ids.map((_, i) => hoverText(series, i, fields(series))),
      hovertemplate: '%{text}<extra></extra>',
    }));
}

function render2d(surface, payload, context, options) {
  if (!payload.series.some((series) => series.count > 0)) {
    message(surface, 'No features matched the current feature sets.');
    return;
  }
  const points = selectedPoints(payload, context.selectedFeatures);
  // Analogue vectors (the mass defect plot): arrows between features, kept
  // as layout annotations so that editing them never rebuilds the points.
  const vectors = options.vectors || null;
  const annotations = () => (vectors && vectors.length
    ? vectorAnnotations(vectors, coordinates(payload)) : []);

  const fresh = !drawSelectable(surface, [payload, options.grid, options.key], () => {
    const allX = payload.series.flatMap((series) => series.x || []);
    const allY = payload.series.flatMap((series) => series.y || []);

    // `grid: true` only for the plots whose desktop counterpart calls
    // ax.grid() -- m/z vs RT does not, the mass-defect and quality views do.
    const axis = options.grid ? gridded() : AXIS;
    // Retention time, m/z and mass defect all start at zero on the desktop
    // (`set_xlim(0, ...)`/`set_ylim(0, ...)`); only the ceiling is autoscaled
    // here so a dataset larger than the desktop's fixed window still fits.
    const range = (explicit, values, fromZero) =>
      explicit || (fromZero ? originRange(values) : paddedRange(values));
    return {
      traces: [...(options.extraTraces || []), ...scatterTraces(payload, options.fields)],
      layout: baseLayout({
        xaxis: { ...axis, title: axisTitle(payload.x_label),
                 range: range(options.xRange, allX, options.xFromZero !== false) },
        yaxis: { ...axis, title: axisTitle(payload.y_label),
                 range: range(options.yRange || payload.y_range, allY,
                              options.yFromZero !== false) },
        shapes: options.shapes || [],
        annotations: annotations(),
      }),
      config: imageFormat(payload.plot),
    };
  }, points, { flags: flaggedPoints(payload, context.flags) });

  if (!fresh && (surface._vectors || null) !== vectors) {
    Plotly.relayout(surface, { annotations: annotations() });
  }
  surface._vectors = vectors;

  // The click handler closes over the payload, so it only needs rebinding
  // when the plot itself was rebuilt.
  if (fresh) onSelect(surface, (pt) => pt.customdata, context.onSelectFeature);
}

/** Compound -> [x, y] for every point in a payload, made once per payload. */
function coordinates(payload) {
  if (!payload._coordinates) {
    const map = new Map();
    for (const series of payload.series) {
      const list = series.ids || [];
      for (let i = 0; i < list.length; i += 1) {
        if (series.x[i] !== null && series.y[i] !== null) map.set(list[i], [series.x[i], series.y[i]]);
      }
    }
    payload._coordinates = map;
  }
  return payload._coordinates;
}

/** Coordinates and colour of every flagged compound in a payload. `flags`
 *  is a Map of compound -> colour. */
function flaggedPoints(payload, flags) {
  const points = [];
  if (!flags || !flags.size) return points;
  for (const series of payload.series) {
    const list = series.ids || [];
    for (let i = 0; i < list.length; i += 1) {
      const colour = flags.get(list[i]);
      if (!colour) continue;
      const point = { x: series.x[i], y: series.y[i], colour };
      if (series.z) point.z = series.z[i];
      points.push(point);
    }
  }
  return points;
}

/** Coordinates of every selected compound in a payload, for the highlight
 *  markers. `ids` is the selection as a Set. */
function selectedPoints(payload, ids) {
  const points = [];
  if (!ids || !ids.size) return points;
  for (const series of payload.series) {
    const list = series.ids || [];
    for (let i = 0; i < list.length; i += 1) {
      if (!ids.has(list[i])) continue;
      const point = { x: series.x[i], y: series.y[i] };
      if (series.z) point.z = series.z[i];
      points.push(point);
    }
  }
  return points;
}

export function mzrt(surface, payload, context) {
  render2d(surface, payload, context, {
    fields: (series) => [
      ['m/z', series.y, 4],
      ['RT', series.x, 3],
    ],
  });
}

// Fill opacity of the 95, 80 and 50% regions. They are nested, so the
// inner ones build up over the outer.
const REGION_ALPHA = [0.14, 0.2, 0.28];

/** The chosen classes' reference regions, as layout shapes under the points,
 *  and a legend entry for each. */
function referenceLayers(reference, chosen) {
  const shapes = [];
  const traces = [];
  if (!reference || !chosen || !chosen.size) return { shapes, traces, key: '' };
  const shown = reference.classes.filter((entry) => chosen.has(entry.name));
  for (const entry of shown) {
    // Largest region first, so each smaller one is drawn over it.
    [...entry.regions].reverse().forEach((path, i) => {
      if (!path) return;
      shapes.push({
        type: 'path', path, xref: 'x', yref: 'y', layer: 'below', fillrule: 'evenodd',
        fillcolor: rgba(entry.colour, REGION_ALPHA[i]), line: { width: 0 },
      });
    });
    if (entry.regions[0]) {
      shapes.push({
        type: 'path', path: entry.regions[0], xref: 'x', yref: 'y', layer: 'below',
        fillcolor: 'rgba(0,0,0,0)', line: { color: entry.colour, width: 0.8 },
      });
    }
    traces.push({
      type: 'scatter', mode: 'markers', x: [null], y: [null], hoverinfo: 'skip',
      name: `${entry.name} (reference)`,
      marker: { symbol: 'square', size: 11, color: rgba(entry.colour, 0.45),
                line: { color: entry.colour, width: 1 } },
    });
  }
  return { shapes, traces, key: `${reference.ion}:${shown.map((entry) => entry.name).join('|')}` };
}

export function massdefect(surface, payload, context, options = {}) {
  // The three grey reference lines from the desktop's "Mass Defect
  // Guidelines" toggle, drawn as layout shapes so they sit under the points.
  const guidelines = (payload.guidelines || []).map((line) => ({
    type: 'line', x0: line.x[0], y0: line.y[0], x1: line.x[1], y1: line.y[1],
    line: { color: 'dimgrey', width: 1 }, layer: 'below',
  }));
  const layers = referenceLayers(options.reference, options.chosen);
  render2d(surface, payload, context, {
    yRange: [0, 1],
    grid: true,
    shapes: [...layers.shapes, ...guidelines],
    extraTraces: layers.traces,
    key: layers.key,
    vectors: context.analogues,
    fields: (series) => [
      ['m/z', series.x, 4],
      ['Mass defect', series.y, 4],
    ],
  });
}

export function quality(surface, payload, context) {
  render2d(surface, payload, context, {
    grid: true,
    fields: (series) => [
      ['m/z', series.y, 4],
      ['RT', series.x, 3],
    ],
  });
}

export function fc3d(surface, payload, context) {
  if (!payload.series.some((series) => series.count > 0)) {
    message(surface, 'No features with a fold change to plot.');
    return;
  }
  const points = selectedPoints(payload, context.selectedFeatures)
    .filter((point) => point.z !== null && point.z !== undefined);

  // Scene axes ignore `rangemode`, unlike their 2D counterparts -- setting it
  // there left retention time starting at -0.29 and m/z at -56. The limits
  // have to be given outright, the way the desktop hardcodes `set_ylim`.
  const plotted = payload.series.filter((series) => series.count > 0);
  const zeroTo = (pick) => originRange(plotted.flatMap(pick));

  const fresh = !drawSelectable(surface, [payload], () => ({
    traces: plotted
      .map((series) => ({
        type: 'scatter3d',
        mode: 'markers',
        name: `${series.name} (${series.count})`,
        x: series.x, y: series.y, z: series.z,
        customdata: series.ids,
        marker: { size: 3, color: series.colour, opacity: 0.85 },
        text: series.ids.map((id, i) =>
          `<b>${id}</b><br>log2 FC: ${num(series.x[i], 3)}`
          + `<br>RT: ${num(series.y[i], 3)}<br>m/z: ${num(series.z[i], 4)}`),
        hovertemplate: '%{text}<extra></extra>',
      })),
    config: imageFormat('fc3d'),
    layout: baseLayout({
      margin: { l: 0, r: 0, t: 24, b: 0 },
      scene: {
        // Scene axis titles have to be objects: Plotly dropped the bare-string
        // form, and a string is silently ignored, leaving the axes labelled
        // "x", "y" and "z". x is log2 fold change, which is signed; retention
        // time and m/z are not, and the desktop starts both at zero.
        xaxis: { title: axisTitle(payload.x_label), gridcolor: '#cfcfcf',
                 backgroundcolor: '#ededed', showbackground: true },
        yaxis: { title: axisTitle(payload.y_label), gridcolor: '#cfcfcf',
                 backgroundcolor: '#ededed', showbackground: true,
                 range: zeroTo((series) => series.y || []) },
        zaxis: { title: axisTitle(payload.z_label), gridcolor: '#cfcfcf',
                 backgroundcolor: '#ededed', showbackground: true,
                 range: zeroTo((series) => series.z || []) },
      },
    }),
  }), points, { marker3d: true, flags: flaggedPoints(payload, context.flags) });

  if (fresh) onSelect(surface, (pt) => pt.customdata, context.onSelectFeature);
}
