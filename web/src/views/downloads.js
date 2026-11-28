/* Downloads: every file the pipeline wrote for this run.
 *
 * Same set the desktop leaves in its output directory (docs/user-guide/
 * outputs.md), including the `.mpct` session file -- so an analysis run here
 * can be downloaded and reopened in the desktop app, and the GNPS2 exports
 * (`_filtered_source`, `_reindexed`) can be submitted directly. */

import { api } from '../api.js';
import { store } from '../state.js';
import { bytes, clear, el } from '../util.js';

const runId = () => (store.get('run') || {}).run_id;

export function buildDownloadsView() {
  const node = el('div');
  const host = el('div');

  const load = async () => {
    const id = runId();
    clear(host);
    if (!id) return;
    let items;
    try {
      items = await api.downloads(id);
    } catch (error) {
      host.append(el('div', { class: 'notice error', text: error.message }));
      return;
    }

    if (!items.length) {
      host.append(el('div', { class: 'notice warn', text: 'This run produced no output files.' }));
      return;
    }

    const body = el('tbody');
    for (const item of items) {
      body.append(el('tr', {}, [
        el('td', {}, [el('a', { href: api.downloadUrl(id, item.key), text: item.name,
                                style: { color: 'var(--accent)' } })]),
        el('td', { text: item.description }),
        el('td', { class: 'num', text: bytes(item.size) }),
      ]));
    }

    host.append(
      el('table', { class: 'data downloads' }, [
        el('thead', {}, [el('tr', {}, [
          el('th', { text: 'File' }), el('th', { text: 'Contents' }), el('th', { class: 'num', text: 'Size' }),
        ])]),
        body,
      ]),
      el('div', { class: 'btn-row' }, [
        el('a', { class: 'btn primary', href: api.downloadAllUrl(id), text: 'Download all (.zip)' }),
      ]),
    );
  };

  node.append(el('h2', { text: 'Downloads' }));
  node.append(host);

  return { id: 'downloads', label: 'Downloads', group: 'Results', requiresRun: true,
           node, onShow: load };
}
