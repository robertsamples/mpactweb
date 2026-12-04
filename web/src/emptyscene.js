/* A small dinosaur picture for empty states: above the text of an empty or
 * failed plot, and in an empty Feature Info table.
 *
 * One scene per run: the run id picks it, so every view of a run shows the
 * same one and the next run may show another. Images are drawn one pixel per
 * sprite pixel (temp/tools/empty_scenes/scenes.py --export web/assets/empty)
 * and scaled up here with nearest-neighbour sampling, as the Run view's
 * dinosaur is. "light" suits the plot canvas, "dark" the app's panels. */

import { store } from './state.js';

const ASSETS = '/assets/empty';
const SCENES = ['chicken', 'magnifier', 'sleeping', 'tumbleweed'];
const SCALE = 3;

/** FNV-1a: the same run id always picks the same scene. */
function hash(text) {
  let h = 0x811c9dc5;
  for (let i = 0; i < text.length; i += 1) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return h >>> 0;
}

/** The current run's scene name (the first one before any run exists). */
export function sceneName() {
  const id = (store.get('run') || {}).run_id;
  return SCENES[id ? hash(id) % SCENES.length : 0];
}

/** An <img> of the current run's scene for a light or dark background. */
export function emptyScene(tone = 'light') {
  const img = document.createElement('img');
  img.className = 'empty-scene';
  img.alt = '';
  img.draggable = false;
  // Width only: the height follows, and max-width (app.css) can still shrink
  // it in a small plot.
  img.addEventListener('load', () => { img.style.width = `${img.naturalWidth * SCALE}px`; });
  img.src = `${ASSETS}/${sceneName()}_${tone}.png`;
  return img;
}
