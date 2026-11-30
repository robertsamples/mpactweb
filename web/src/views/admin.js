/* The Admin page: who has signed up, from where (by email domain), and what
 * each account is -- a CMS member (internal, and the MS/MS search also uses
 * the internal libraries), internal (sees the class datasets, no quota),
 * external, or blocked. Shown only to the addresses in MPACT_ADMIN_EMAILS. */

import { api } from '../api.js';
import { bytes, clear, el, field, helpTip, timeAgo, toast } from '../util.js';

const ROLE_LABEL = { cms: 'CMS member', internal: 'Internal', external: 'External', blocked: 'Blocked' };
const GB = 1024 ** 3;

// Text columns sort A to Z first; dates and numbers largest first.
const COLUMNS = [
  { label: 'Address', key: 'email', text: true },
  { label: 'Role', key: 'role', text: true, value: (u) => ROLE_LABEL[u.role] || u.role },
  { label: 'Status', key: 'status', text: true },
  { label: 'Signed up', key: 'created' },
  { label: 'Last active', key: 'last_seen' },
  { label: 'Analyses', key: 'runs', num: true },
  { label: 'Storage', key: 'storage_bytes', num: true },
];

export function buildAdminView() {
  const node = el('div', { class: 'admin-view' });
  let filter = '';
  let data = null;
  let sort = { key: 'created', dir: -1 };
  let freeTarget = 10;
  let preview = null;       // a dry run of Free space, until deleted or changed
  let pruning = false;

  async function load() {
    try {
      data = await api.adminUsers();
    } catch (error) {
      clear(node).append(el('div', { class: 'notice error', text: error.message }));
      return;
    }
    render();
  }

  async function change(email, patch) {
    try {
      await api.adminUpdate({ email, ...patch });
      await load();
    } catch (error) {
      toast(error.message, 'error');
    }
  }

  function summary() {
    const users = data.users;
    const now = Date.now() / 1000;
    const count = (test) => users.filter(test).length;
    const stat = (label, value) => el('div', { class: 'stat' }, [
      el('div', { class: 'value', text: String(value) }), el('div', { class: 'label', text: label })]);
    return el('section', { class: 'section' }, [
      el('h3', { text: 'Overview' }),
      el('div', { class: 'stat-row' }, [
        stat('Accounts', users.length),
        stat('CMS members', count((u) => u.role === 'cms')),
        stat('Internal', count((u) => u.role === 'internal')),
        stat('External', count((u) => u.role === 'external')),
        stat('Waiting for approval', count((u) => u.status === 'pending')),
        stat('Signed up, last 7 days', count((u) => now - u.created < 7 * 86400)),
        stat('Active, last 7 days', count((u) => u.last_seen && now - u.last_seen < 7 * 86400)),
      ]),
      el('p', { class: 'muted' }, [
        `Sign-up is ${data.signup === 'approval' ? 'by approval for outside addresses' : 'open'}. `,
        `Internal domains: ${data.internal_domains.join(', ') || 'none'}. `,
        'External quota: ',
        data.quota.external_runs ? `${data.quota.external_runs} analyses` : 'no run limit',
        ', ',
        data.quota.external_storage_mb ? `${data.quota.external_storage_mb.toLocaleString()} MB` : 'no storage limit',
        '. ',
        data.mail ? '' : el('strong', { text: 'Email is not set up: nobody can sign in.' }),
      ]),
    ]);
  }

  function domains() {
    const body = el('tbody', {}, data.domains.map((row) => el('tr', {}, [
      el('td', { text: row.domain }),
      el('td', { class: 'num', text: String(row.count) }),
      el('td', { text: ROLE_LABEL[row.role] || row.role }),
    ])));
    return el('section', { class: 'section' }, [
      el('h3', {}, [el('span', { text: 'Sign-ups by domain' }),
                    helpTip('All that is recorded about where people are from.')]),
      data.domains.length
        ? el('table', { class: 'data' }, [
          el('thead', {}, [el('tr', {}, [el('th', { text: 'Domain' }), el('th', { class: 'num', text: 'Accounts' }),
                                         el('th', { text: 'By default' })])]),
          body])
        : el('p', { class: 'muted', text: 'Nobody has signed up yet.' }),
    ]);
  }

  function sorted(list) {
    const column = COLUMNS.find((c) => c.key === sort.key);
    const value = column.value || ((u) => u[column.key]);
    return [...list].sort((a, b) => {
      const x = value(a);
      const y = value(b);
      if (x == null || y == null) return (x == null) - (y == null);   // blanks last
      const order = column.text ? String(x).localeCompare(String(y)) : x - y;
      return order * sort.dir || a.email.localeCompare(b.email);
    });
  }

  function header(column) {
    const active = sort.key === column.key;
    return el('th', {
      class: column.num ? 'num' : '',
      on: { click: () => {
        sort = active ? { key: column.key, dir: -sort.dir }
          : { key: column.key, dir: column.text ? 1 : -1 };
        render();
      } },
    }, [column.label, el('span', { class: active ? 'sort' : '',
                                   text: active ? (sort.dir > 0 ? ' ▲' : ' ▼') : '' })]);
  }

  function users() {
    const limit = data.storage_limit_gb * GB;
    const shown = sorted(data.users.filter((u) => !filter || u.email.includes(filter)));
    const roleSelect = (user) => {
      const select = el('select', {
        title: 'Automatic follows the address: internal domains and the allowlist are internal',
        on: { change: (event) => {
          const value = event.target.value;
          if (value === 'auto') change(user.email, { reset_role: true });
          else change(user.email, { role: value });
        } },
      }, [
        el('option', { value: 'auto', text: `Automatic (${ROLE_LABEL[user.automatic_role]})`,
                       selected: !user.role_override }),
        ...['cms', 'internal', 'external', 'blocked'].map((role) => el('option', {
          value: role, text: ROLE_LABEL[role], selected: user.role_override === role })),
      ]);
      if (user.admin) select.disabled = true;
      return select;
    };
    const rows = shown.map((user) => el('tr', { class: user.role === 'blocked' ? 'muted' : '' }, [
      el('td', {}, [el('span', { text: user.email }),
                    user.admin ? el('span', { class: 'pill', text: 'admin' }) : null]),
      el('td', {}, [roleSelect(user)]),
      el('td', {}, [user.status === 'pending'
        ? el('button', { class: 'btn small primary', type: 'button', text: 'Approve',
                         on: { click: () => change(user.email, { approve: true }) } })
        : el('span', { class: 'muted', text: 'active' })]),
      el('td', { text: new Date(user.created * 1000).toLocaleDateString() }),
      el('td', { text: user.last_seen ? timeAgo(user.last_seen) : '' }),
      el('td', { class: 'num', text: String(user.runs) }),
      limit && user.storage_bytes > limit
        ? el('td', { class: 'num over-limit', text: bytes(user.storage_bytes),
                     title: 'Over the storage limit' })
        : el('td', { class: 'num', text: bytes(user.storage_bytes) }),
    ]));
    const search = el('input', {
      type: 'search', placeholder: 'find an address', value: filter,
      on: { input: (event) => { filter = event.target.value.trim().toLowerCase(); render(); } },
    });
    return el('section', { class: 'section' }, [
      el('h3', {}, [el('span', { text: 'Accounts' }), search]),
      el('div', { class: 'table-wrap' }, [el('table', { class: 'data admin-users' }, [
        el('thead', {}, [el('tr', {}, COLUMNS.map(header))]),
        el('tbody', {}, rows.length ? rows
          : [el('tr', {}, [el('td', { colSpan: 7, class: 'muted', text: 'No accounts match.' })])]),
      ])]),
    ]);
  }

  async function saveLimit(value) {
    try {
      await api.adminSettings({ storage_limit_gb: value });
      await load();
    } catch (error) { toast(error.message, 'error'); }
  }

  async function freeSpace(dryRun) {
    pruning = true;
    render();
    try {
      const result = await api.adminPrune(freeTarget, dryRun);
      if (dryRun) {
        preview = result;
      } else {
        preview = null;
        toast(`Deleted ${result.runs.length} analyses; ${(result.free / GB).toFixed(1)} GB free`, 'ok');
      }
    } catch (error) {
      toast(error.message, 'error');
    } finally {
      pruning = false;
    }
    if (dryRun) render(); else await load();
  }

  function previewTable() {
    if (!preview) return null;
    if (!preview.runs.length) {
      return el('p', { class: 'muted', text: preview.free_before >= preview.target
        ? `${(preview.free_before / GB).toFixed(1)} GB is already free. Nothing to delete.`
        : 'No analyses can be deleted.' });
    }
    const total = preview.runs.reduce((sum, run) => sum + run.bytes, 0);
    const rows = preview.runs.map((run) => el('tr', {}, [
      el('td', { text: run.email || '' }),
      el('td', { text: run.label || run.run_id }),
      el('td', { text: new Date(run.started_at * 1000).toLocaleString() }),
      el('td', { class: 'num', text: bytes(run.bytes) }),
    ]));
    return el('div', { class: 'prune-preview' }, [
      el('p', {}, [
        `${preview.runs.length} analyses, ${bytes(total)}, oldest first. `
        + `Free afterwards: ${(preview.free / GB).toFixed(1)} GB.`,
        preview.skipped ? ` ${preview.skipped} running ${preview.skipped === 1 ? 'is' : 'are'} kept.` : '',
      ]),
      el('div', { class: 'table-wrap' }, [el('table', { class: 'data admin-prune' }, [
        el('thead', {}, [el('tr', {}, [el('th', { text: 'Address' }), el('th', { text: 'Analysis' }),
                                       el('th', { text: 'Started' }), el('th', { class: 'num', text: 'Size' })])]),
        el('tbody', {}, rows),
      ])]),
      el('div', { class: 'btn-row' }, [
        el('button', { class: 'btn small danger', type: 'button', disabled: pruning,
                       text: `Delete ${preview.runs.length} analyses`,
                       on: { click: () => freeSpace(false) } }),
        el('button', { class: 'btn small', type: 'button', text: 'Cancel',
                       on: { click: () => { preview = null; render(); } } }),
      ]),
    ]);
  }

  function storage() {
    const { free, total } = data.disk;
    const limitInput = el('input', { type: 'number', min: 0, step: 'any',
                                     value: data.storage_limit_gb || 0 });
    const targetInput = el('input', {
      type: 'number', min: 0, step: 'any', value: freeTarget,
      on: { change: (event) => {
        const value = parseFloat(event.target.value);
        if (Number.isNaN(value) || value < 0) { event.target.value = freeTarget; return; }
        freeTarget = value;
        if (preview) { preview = null; render(); }
      } },
    });
    return el('section', { class: 'section' }, [
      el('h3', {}, [el('span', { text: 'Storage' }),
                    el('span', { class: 'hint',
                                 text: `${(free / GB).toFixed(1)} GB free of ${(total / GB).toFixed(1)} GB` })]),
      el('div', { class: 'field-row' }, [
        field('Storage Limit per Account (GB)', el('div', { class: 'btn-row' }, [
          limitInput,
          el('button', { class: 'btn small', type: 'button', text: 'Save', on: { click: () => {
            const value = parseFloat(limitInput.value);
            if (Number.isNaN(value) || value < 0) { toast('Enter 0 or more', 'error'); return; }
            saveLimit(value);
          } } }),
        ]), 'Accounts over this cannot start an analysis until they delete old ones. '
            + 'Applies to every role. 0 is no limit.'),
        field('Free Space Target (GB)', el('div', { class: 'btn-row' }, [
          targetInput,
          el('button', { class: 'btn small', type: 'button', disabled: pruning,
                         text: pruning ? 'Working…' : 'Free space…',
                         on: { click: () => freeSpace(true) } }),
        ]), 'Deletes the oldest analyses of every account until the disk has this much free. '
            + 'Running analyses and uploaded files are kept. The same cleanup runs nightly '
            + 'at 08:00 UTC with 10 GB.'),
      ]),
      previewTable(),
    ]);
  }

  function allowlist() {
    const input = el('input', { type: 'text', placeholder: 'colleague@umass.edu  or  @umass.edu' });
    const add = async (event) => {
      event.preventDefault();
      if (!input.value.trim()) return;
      try {
        await api.adminAllow(input.value.trim());
        await load();
      } catch (error) { toast(error.message, 'error'); }
    };
    return el('section', { class: 'section' }, [
      el('h3', {}, [el('span', { text: 'Collaborators' }),
                    helpTip('Addresses or whole domains treated as internal, before or after they sign up.')]),
      el('div', { class: 'allowlist' }, data.allowlist.length
        ? data.allowlist.map((entry) => el('span', { class: 'pill allow-entry' }, [
          el('span', { text: entry }),
          el('button', { type: 'button', text: '×', title: 'Remove',
                         on: { click: async () => {
                           try { await api.adminDisallow(entry); await load(); } catch (error) { toast(error.message, 'error'); }
                         } } }),
        ]))
        : [el('span', { class: 'muted', text: 'None yet.' })]),
      el('form', { class: 'btn-row', style: { marginTop: '10px' }, on: { submit: add } }, [
        input, el('button', { class: 'btn small', type: 'submit', text: 'Add' }),
      ]),
    ]);
  }

  function render() {
    const focused = document.activeElement && node.contains(document.activeElement)
      && document.activeElement.type === 'search';
    clear(node).append(el('h2', { text: 'Admin' }), summary(), users(), storage(), domains(), allowlist());
    if (focused) {
      const search = node.querySelector('input[type=search]');
      search.focus();
      search.setSelectionRange(search.value.length, search.value.length);
    }
  }

  return { id: 'admin', label: 'Accounts', group: 'Admin', node, onShow: load };
}
