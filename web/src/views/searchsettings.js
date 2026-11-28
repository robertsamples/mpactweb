/* Search settings of a finished run, opened from Feature Info and saved with
 * the run: ppm threshold, adducts, and the fragments an MS/MS match needs.
 * The taxon is the hit filter bar's. */

import { api } from '../api.js';
import { clear, el, toast } from '../util.js';

let dialog = null;

/** Opens the dialog for run `runId`. `onSaved()` runs after a save, and
 *  should search again with the new settings. */
export async function showSearchSettings(runId, { onSaved } = {}) {
  if (!dialog) {
    dialog = el('dialog', { class: 'search-settings' });
    dialog.addEventListener('click', (event) => {
      if (event.target === dialog) dialog.close();
    });
    document.body.append(dialog);
  }
  let payload;
  try {
    payload = await api.searchSettings(runId);
  } catch (error) {
    toast(error.message, 'error');
    return;
  }
  render(runId, payload, onSaved);
  dialog.showModal();
}

function render(runId, payload, onSaved) {
  const draft = { ...payload.settings, search_adducts: [...payload.settings.search_adducts] };
  const forms = payload.forms;

  const ppm = el('input', {
    type: 'number', class: 'short', min: 0.1, max: 1000, step: 0.5, value: draft.ppmthresh,
    on: { input: (event) => { draft.ppmthresh = parseFloat(event.target.value); } },
  });
  const count = (key) => el('input', {
    type: 'number', class: 'short', min: 1, max: 50, step: 1, value: draft[key],
    on: { input: (event) => { draft[key] = parseInt(event.target.value, 10); } },
  });
  const fragments = el('div', { class: 'ss-row' }, [
    el('label', { class: 'ss-inline' }, [el('span', { text: 'Precursor match' }),
                                         count('msms_min_fragments')]),
    el('label', { class: 'ss-inline' }, [el('span', { text: 'Analogue' }),
                                         count('msms_min_fragments_analogue')]),
  ]);
  const chosen = new Set(draft.search_adducts);
  const formList = el('div', { class: 'ion-forms' }, forms.forms.map((form) => el('label', {
    class: 'check ion-form',
  }, [
    el('input', {
      type: 'checkbox', checked: chosen.has(form.label),
      on: { change: (event) => {
        if (event.target.checked) chosen.add(form.label); else chosen.delete(form.label);
      } },
    }),
    el('span', { class: 'ion-label', text: form.label }),
    el('span', { class: 'ion-delta',
                 text: `${form.added >= 0 ? '+' : '−'}${Math.abs(form.added).toFixed(4)}` }),
  ])));

  const save = el('button', { class: 'btn primary', type: 'button', text: 'Apply' });
  const finish = async (work) => {
    save.disabled = true;
    try {
      await work();
      dialog.close();
      if (onSaved) await onSaved();
    } catch (error) {
      toast(error.message, 'error');
      save.disabled = false;
    }
  };
  save.addEventListener('click', () => {
    if (!(draft.ppmthresh > 0)) {
      toast('ppm threshold must be positive', 'error');
      return;
    }
    if (!(draft.msms_min_fragments >= 1 && draft.msms_min_fragments_analogue >= 1)) {
      toast('Matched fragments must be at least 1', 'error');
      return;
    }
    finish(() => api.setSearchSettings(runId, {
      ppmthresh: draft.ppmthresh,
      // In the order the mode lists them.
      search_adducts: forms.forms.map((form) => form.label).filter((label) => chosen.has(label)),
      msms_min_fragments: draft.msms_min_fragments,
      msms_min_fragments_analogue: draft.msms_min_fragments_analogue,
    }));
  });

  clear(dialog).append(
    el('div', { class: 'ss-head' }, [el('h3', { text: 'Search settings' })]),
    el('div', { class: 'field' }, [el('label', { text: 'ppm threshold' }), ppm]),
    el('div', { class: 'field' }, [el('label', { text: `Adducts (${forms.name})` }), formList]),
    el('div', { class: 'field' }, [el('label', { text: 'MS/MS matched fragments (min.)' }),
                                   fragments]),
    el('div', { class: 'ss-foot' }, [
      el('span', { class: 'spacer' }),
      el('button', { class: 'btn', type: 'button', text: 'Cancel',
                     on: { click: () => dialog.close() } }),
      save,
    ]),
  );
}
