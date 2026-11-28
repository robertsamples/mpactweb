/* The warning shown before dynamic FDR is turned on. "Do not show this
 * message for 30 days" is kept with the workspace (api.preferences), so it
 * follows an account between browsers. */

import { api } from '../api.js';
import { el } from '../util.js';

const QUIET_DAYS = 30;
let dialog = null;

/** Resolves true to go ahead, false to cancel. */
export async function confirmDynamicFdr() {
  try {
    const { fdr_warning_until: until } = await api.preferences();
    if (until && until * 1000 > Date.now()) return true;
  } catch { /* no preferences: show the warning */ }

  if (!dialog) {
    dialog = el('dialog', { class: 'fdr-warning' });
    document.body.append(dialog);
  }
  const quiet = el('input', { type: 'checkbox' });
  return new Promise((resolve) => {
    const finish = async (go) => {
      dialog.close();
      if (go && quiet.checked) {
        try {
          await api.setPreferences({ fdr_warning_until: Date.now() / 1000 + QUIET_DAYS * 86400 });
        } catch { /* it shows again next time */ }
      }
      resolve(go);
    };
    dialog.replaceChildren(
      el('h3', { class: 'fdr-warning-title', text: 'Warning' }),
      el('p', { text: 'Dynamic FDR recalculates q-values over only the features left by the '
                      + 'table\'s filters. Fold change, p, q, selection, flags and Sets of the '
                      + 'two compared groups do not count as filters.' }),
      el('p', { text: 'Use it only to leave out features you planned not to test before seeing '
                      + 'the results, such as media components, or features before the solvent '
                      + 'front or during re-equilibration.' }),
      el('p', { text: 'Choosing filters after looking at the results increases false positives '
                      + '(Type I errors) and amounts to p-hacking.' }),
      el('label', { class: 'check' }, [quiet,
        el('span', { text: `Do not show this message for ${QUIET_DAYS} days` })]),
      el('div', { class: 'fdr-warning-foot' }, [
        el('span', { class: 'spacer' }),
        el('button', { class: 'btn', type: 'button', text: 'Cancel',
                       on: { click: () => finish(false) } }),
        el('button', { class: 'btn danger', type: 'button',
                       text: 'Continue, I know what I\'m doing',
                       on: { click: () => finish(true) } }),
      ]),
    );
    dialog.oncancel = (event) => { event.preventDefault(); finish(false); };
    dialog.showModal();
  });
}
