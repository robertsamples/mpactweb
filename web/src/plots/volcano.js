/* Volcano plot.
 *
 * The server sends every point's log2 fold change and -log10 p/q once; the
 * red / blue / black classification is re-applied here as the thresholds
 * move, so dragging the p-q or fold-change box redraws instantly instead of
 * re-querying. The rule is the desktop's: significant means past the p/q
 * line AND past the fold-change line, and the sign of the fold change then
 * splits enriched (red) from depleted (blue). */

import { num } from '../util.js';
import { axisTitle, baseLayout, drawSelectable, gridded, imageFormat,
         message, onSelect, originRange, paddedRange } from './base.js';

const CLASS_LABEL = { up: 'Enriched', down: 'Depleted', ns: 'Not significant' };

function classify(payload, pqthresh, fcthresh) {
  const pqCut = pqthresh > 0 ? -Math.log10(pqthresh) : Infinity;
  const fcCut = fcthresh > 0 ? Math.log2(fcthresh) : Infinity;
  const buckets = { up: [], down: [], ns: [] };

  for (const series of payload.series) {
    for (let i = 0; i < series.x.length; i += 1) {
      const fc = series.x[i];
      const pq = series.y[i];
      if (fc === null || pq === null) continue;
      const significant = pq >= pqCut && Math.abs(fc) >= fcCut;
      const bucket = !significant ? 'ns' : (fc > 0 ? 'up' : 'down');
      buckets[bucket].push({
        x: fc, y: pq, id: series.ids[i],
        mz: series.mz ? series.mz[i] : null,
        rt: series.rt ? series.rt[i] : null,
        set: series.name,
      });
    }
  }
  return { buckets, pqCut, fcCut };
}

/** Classification is per-threshold, not per-selection: cache it on the payload
 *  so moving the highlight does not re-bucket a thousand points and rebuild
 *  their hover strings. */
function classified(payload, pqthresh, fcthresh) {
  const key = `${pqthresh}|${fcthresh}`;
  if (!payload._classified || payload._classified.key !== key) {
    payload._classified = { key, ...classify(payload, pqthresh, fcthresh) };
  }
  return payload._classified;
}

/** The enriched / depleted / not-significant counts at these thresholds. */
export function volcanoCounts(payload, options = {}) {
  const { buckets } = classified(payload, options.pqthresh ?? payload.thresholds.pq,
                                 options.fcthresh ?? payload.thresholds.fc);
  return { up: buckets.up.length, down: buckets.down.length, ns: buckets.ns.length };
}

export function volcano(surface, payload, context, options = {}) {
  const pqthresh = options.pqthresh ?? payload.thresholds.pq;
  const fcthresh = options.fcthresh ?? payload.thresholds.fc;
  const { buckets, pqCut, fcCut } = classified(payload, pqthresh, fcthresh);

  const total = buckets.up.length + buckets.down.length + buckets.ns.length;
  if (!total) {
    message(surface, 'No features with both a fold change and a p-value -- check the '
                     + 'experimental and control groups for this run.');
    return { up: 0, down: 0, ns: 0 };
  }

  const cache = payload._classified;
  if (!cache.traces) {
    cache.traces = ['ns', 'down', 'up'].map((key) => {
      const points = buckets[key];
      return {
        type: 'scattergl',
        mode: 'markers',
        name: `${CLASS_LABEL[key]} (${points.length})`,
        x: points.map((p) => p.x),
        y: points.map((p) => p.y),
        customdata: points.map((p) => p.id),
        marker: { size: 6, color: payload.class_colours[key], opacity: 0.55,
                  line: { width: 0 } },
        text: points.map((p) =>
          `<b>${p.id}</b><br>log2 FC: ${num(p.x, 3)}<br>${payload.pq_variable}: ${num(p.y, 3)}`
          + (p.mz === null ? '' : `<br>m/z: ${num(p.mz, 4)}`)
          + (p.rt === null ? '' : `<br>RT: ${num(p.rt, 3)}`)),
        hovertemplate: '%{text}<extra></extra>',
      };
    });
  }
  const traces = cache.traces;

  const selected = context.selectedFeatures;
  const points = [];
  if (selected && selected.size) {
    for (const key of ['up', 'down', 'ns']) {
      for (const point of buckets[key]) if (selected.has(point.id)) points.push(point);
    }
  }

  const flagged = [];
  if (context.flags && context.flags.size) {
    for (const key of ['up', 'down', 'ns']) {
      for (const point of buckets[key]) {
        const colour = context.flags.get(point.id);
        if (colour) flagged.push({ x: point.x, y: point.y, colour });
      }
    }
  }

  const allX = traces.flatMap((trace) => trace.x || []);
  const allY = traces.flatMap((trace) => trace.y || []);
  const xRange = paddedRange(allX) || [-7, 7];
  // The desktop's `set_ylim(0, maxpval*1.1)` exactly: significance starts at
  // zero, with headroom above the most significant point. Markers sitting at
  // y = 0 are half-clipped by the frame, which is also what matplotlib does
  // with its default clip_on, so this matches the desktop rather than
  // floating the data above a negative stub of axis.
  const yRange = originRange(allY, 0.1) || [0, 1];

  // The threshold lines run the full height and width of the axes, as
  // matplotlib's axvline / axhline do, so they still reach the top when the
  // y axis is raised to clear the key.
  const line = (position) => ({
    type: 'line', ...position,
    line: { color: 'dimgrey', width: 1, dash: 'dot' }, layer: 'below',
  });
  const shapes = [];
  if (Number.isFinite(fcCut)) {
    for (const x of [-fcCut, fcCut]) shapes.push(line({ x0: x, x1: x, yref: 'paper', y0: 0, y1: 1 }));
  }
  if (Number.isFinite(pqCut)) {
    shapes.push(line({ xref: 'paper', x0: 0, x1: 1, y0: pqCut, y1: pqCut }));
  }

  // The thresholds are part of the signature: moving one re-classifies every
  // point, which is a real redraw, while moving the selection is not.
  const fresh = !drawSelectable(surface, [payload, pqthresh, fcthresh], () => ({
    traces,
    layout: baseLayout({
      // Panning and zooming stay within the drawn x range and above 0.
      xaxis: { ...gridded(), title: axisTitle(payload.x_label), range: xRange,
               minallowed: xRange[0], maxallowed: xRange[1] },
      yaxis: { ...gridded(), title: axisTitle(payload.y_label), range: yRange, minallowed: 0 },
      shapes,
    }),
    config: imageFormat('volcano'),
    // The most significant features sit in the top corners, right where
    // the key goes. When no place for it is clear, the y axis is raised to
    // make room above them.
    legendRoom: 'top',
  }), points, { flags: flagged });

  if (fresh) onSelect(surface, (pt) => pt.customdata, context.onSelectFeature);
  return { up: buckets.up.length, down: buckets.down.length, ns: buckets.ns.length };
}
