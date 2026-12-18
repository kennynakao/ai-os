'use strict';

(() => {
  const link = document.createElement('button');
  link.type = 'button';
  link.id = 'agent-open';
  link.title = 'File actions · Review steps with or without a model';
  link.setAttribute('aria-label', link.title);
  link.setAttribute('aria-haspopup', 'dialog');
  link.innerHTML = icon('magic') + '<span>File actions</span>';
  document.querySelector('header .quick').before(link);

  // Decode the local PNG without a URL, a network request or a CSP exception.
  async function preview(target, png) {
    try {
      if (typeof png !== 'string' || !png.startsWith('iVBORw0KGgo')) throw new Error();
      const bytes = Uint8Array.from(atob(png), ch => ch.charCodeAt(0));
      const image = await createImageBitmap(new Blob([bytes], {type: 'image/png'}));
      try {
        if (!target.isConnected) return;
        const canvas = document.createElement('canvas');
        canvas.setAttribute('role', 'img');
        canvas.setAttribute('aria-label', 'Screenshot from the approved step');
        canvas.width = image.width;
        canvas.height = image.height;
        canvas.getContext('2d').drawImage(image, 0, 0);
        target.replaceChildren(canvas);
      } finally {
        image.close();
      }
    } catch {
      target.textContent = 'Could not display this screenshot.';
    }
  }

  // Keep directional overrides and invisible characters visible during review.
  // Ranges are code points so the source itself contains no invisible characters.
  const hidden = new RegExp('[' + [[0x061c, 0x061c], [0x200b, 0x200f], [0x2028, 0x202e], [0x2066, 0x2069],
    [0xfeff, 0xfeff]].map(([a, b]) => String.fromCharCode(a) + '-' + String.fromCharCode(b)).join('') + ']', 'g');
  const visible = text => String(text).replace(
    hidden, ch => '\\u' + ch.charCodeAt(0).toString(16).padStart(4, '0'));
  const json = value => visible(JSON.stringify(value, null, 2));
  // Never call a failed, partial or blocked task complete.
  const outcomes = {complete: 'Complete', partial: 'Partly complete', failed: 'Failed', canceled: 'Canceled'};

  link.addEventListener('click', () => {
    modal('Local agent', `
      <section id="agent-panel">
        <div class="line">
          <strong id="agent-status" role="status"></strong>
          <span class="spacer"></span>
          <button id="agent-trash-open" type="button" title="Files removed or replaced by the agent">Trash</button>
          <button id="agent-refresh" type="button" aria-label="Refresh agent status" title="Refresh status">${icon('refresh')}</button>
        </div>
        <small id="agent-notice" role="status"></small>
        <section id="agent-trash" aria-label="Agent Trash" hidden>
          <div class="line"><strong>Trash</strong><span class="spacer"></span>
            <button id="agent-trash-close" type="button">Close Trash</button></div>
          <small id="agent-trash-note"></small>
          <ul id="agent-trash-list"></ul>
        </section>
        <div id="agent-info" hidden>
          <div id="agent-helper" class="line"><strong id="agent-setup"></strong>
            <progress id="agent-progress" aria-label="Qwen download" max="100" hidden></progress></div>
          <small id="agent-message"></small>
          <button id="agent-setup-retry" type="button" hidden>Retry setup</button>
          <button id="agent-setup-cancel" type="button" hidden>Cancel setup</button>
          <small id="agent-tools"></small>
          <small>Agent folder <bdi id="agent-root"></bdi></small>
        </div>
        <form id="agent-form" autocomplete="off" hidden>
          <section id="agent-examples" aria-label="File action examples" hidden>
            <strong>Try a file action without a model</strong>
            <small id="agent-template-help">Choose an example to fill in a request.</small>
            <div id="agent-choices"></div>
            <small>New folder works in an empty folder. For the other examples, put notes.txt in the Agent folder above or use your own UTF-8 text file.</small>
          </section>
          <label for="agent-model">Planning mode</label>
          <select id="agent-model"></select>
          <label for="agent-goal">What would you like to do?</label>
          <textarea id="agent-goal" rows="3" maxlength="900" placeholder="Find my meeting notes in the agent folder and summarize them."></textarea>
          <small>Proposing a step does not run it. Review each step before allowing it.</small>
          <small id="agent-offline-hint" hidden></small>
          <div class="line"><span class="spacer"></span>
            <button id="agent-plan" type="submit" class="primary">Propose step</button></div>
          <div id="agent-last" class="line" hidden>
            <small id="agent-last-text"></small><span class="spacer"></span>
            <button id="agent-last-undo" type="button" hidden>Undo last edit</button>
          </div>
        </form>
        <div id="agent-turn" hidden>
          <small id="agent-context"></small>
          <p id="agent-answer"></p>
          <div id="agent-action">
            <strong id="agent-tool"></strong>
            <p id="agent-effect"></p>
            <pre id="agent-target" aria-label="Target from the last page read" tabindex="0" hidden></pre>
            <pre id="agent-arguments" aria-label="Exact tool arguments" tabindex="0"></pre>
            <div id="agent-preview" hidden>
              <small id="agent-impact"></small>
              <pre id="agent-diff" aria-label="Before and after diff" tabindex="0"></pre>
            </div>
          </div>
          <section id="agent-proof" aria-label="File verification" hidden>
            <strong>Checked after the step</strong>
            <p id="agent-proof-path"></p>
            <small id="agent-proof-check"></small>
            <small id="agent-proof-hash"></small>
          </section>
          <div id="agent-result"></div>
          <small id="agent-note"></small>
          <div class="line">
            <button id="agent-cancel" type="button">Cancel</button>
            <button id="agent-undo" type="button" hidden>Undo edit</button>
            <span class="spacer"></span>
            <button id="agent-approve" type="button" class="primary" hidden>Allow step</button>
            <button id="agent-next" type="button" class="primary" hidden>Next step</button>
          </div>
        </div>
        <div id="agent-error" role="alert"></div>
      </section>`);
    const dialog = $('modal'), panel = $('agent-panel');
    const field = name => $('agent-' + name);
    const form = field('form'), model = field('model'), goal = field('goal');
    const plan = field('plan'), allow = field('approve'), next = field('next');
    const cancel = field('cancel'), refresh = field('refresh');
    const trashOpen = field('trash-open'), undo = field('undo'), lastUndo = field('last-undo');
    let turn = null, last = null, busy = false, stale = false, timer;
    // Reserved no-model mode from the server. Absent on older servers, so never offered there.
    let offline = null, picked = '', choices = 0, polling = false;
    const current = () => dialog.open && panel.isConnected;

    // Templates only fill a draft. No plan or tool request leaves this handler.
    const examples = [
      ['New folder', 'Create a folder called Samples'],
      ['Read', 'Read notes.txt'],
      ['Copy', 'Copy notes.txt to copy.txt'],
      ['Rename', 'Rename notes.txt to done.txt'],
      ['Folder + copy', 'Create a folder called Archive and copy notes.txt into it'],
    ];
    let template = '';
    for (const [label, text] of examples) {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = label;
      button.title = text;
      button.addEventListener('click', () => {
        if (!current() || !offline || busy || stale || turn || (goal.value && goal.value !== template)) return;
        model.value = picked = offline.id;
        goal.value = template = text;
        field('error').textContent = '';
        field('status').textContent = 'File actions only · no model';
        offlineHint();
        controls();
        goal.focus();
      });
      field('choices').append(button);
    }

    function offlineHint() {
      const on = !!offline && model.value === offline.id;
      goal.placeholder = on ? 'Create a folder called Samples' : 'Find my meeting notes in the agent folder and summarize them.';
      field('offline-hint').hidden = !on;
      field('offline-hint').textContent = on
        ? 'Use exact requests like “' + offline.examples[0] + '”. Summaries need a model.'
        : '';
    }

    function renderTrash(entries) {
      const list = field('trash-list');
      list.replaceChildren();
      field('trash').hidden = false;
      field('trash-note').textContent = entries.length
        ? 'Restore puts a file back at its original path. It never overwrites an existing file.'
        : 'Trash is empty.';
      for (const entry of entries) {
        const item = document.createElement('li');
        const text = document.createElement('span');
        text.textContent = visible(entry.path) + ' · removed ' + entry.deleted + ' · ' + entry.size +
          ' bytes · restores to ' + visible(entry.restore_to);
        item.append(text);
        if (entry.conflict || entry.folder_missing) {
          const warn = document.createElement('small');
          warn.className = 'warn';
          warn.textContent = entry.conflict
            ? 'A file now exists at ' + visible(entry.restore_to) + '. Rename it before restoring.'
            : 'The original folder is missing. Recreate it before restoring.';
          item.append(warn);
        }
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = 'Restore';
        button.disabled = !!(entry.conflict || entry.folder_missing);
        button.addEventListener('click', () => {
          if (!button.disabled && !busy && !stale) request('restore', {ticket: entry.ticket});
        });
        item.append(button);
        list.append(item);
      }
    }

    function controls() {
      refresh.disabled = busy;
      field('setup-retry').disabled = field('setup-cancel').disabled = busy || stale;
      trashOpen.disabled = busy;
      const blocked = busy || stale;
      undo.disabled = blocked || !turn?.undo;
      lastUndo.disabled = blocked || !!turn || !last?.undo;
      model.disabled = blocked || !choices;
      field('examples').hidden = !offline || !!turn;
      const custom = !!goal.value && goal.value !== template;
      field('template-help').textContent = custom ? 'Clear your request to try another example.'
        : 'Choose an example to fill in a request.';
      for (const button of field('choices').children) button.disabled = blocked || custom;
      // A setup poll can finish while the user is composing a goal.
      goal.disabled = busy && !polling;
      plan.disabled = blocked || !!turn || !model.value || !goal.value.trim();
      cancel.disabled = blocked || !turn;
      allow.disabled = blocked || turn?.phase !== 'review' || !turn.id || !turn.tool || !turn.arguments;
      next.disabled = blocked || turn?.phase !== 'result';
    }

    function show(data) {
      const {setup, models, root, desktop, browser} = data;
      turn = data.turn;
      last = data.last || null;
      field('notice').textContent = data.notice || '';
      if (Array.isArray(data.trash?.entries)) renderTrash(data.trash.entries);
      field('last').hidden = !!turn || !last;
      field('last-text').textContent = last
        ? 'Last task · ' + (outcomes[last.outcome] || 'Finished') + ' · ' + last.goal +
          (last.answer ? '\n' + last.answer : '')
        : '';
      lastUndo.hidden = !last?.undo;
      field('info').hidden = false;
      field('helper').hidden = field('message').hidden = setup.state === 'disabled';
      field('setup').textContent = 'Qwen helper · ' + setup.state;
      field('message').textContent = setup.message;
      field('setup-retry').hidden = !['failed', 'deferred', 'unavailable'].includes(setup.state);
      field('setup-cancel').hidden = !['checking', 'downloading'].includes(setup.state);
      const progress = field('progress');
      progress.hidden = setup.state !== 'downloading';
      if (Number.isFinite(setup.progress)) progress.value = setup.progress;
      else progress.removeAttribute('value');
      field('tools').textContent = 'Desktop ' + (desktop ? 'available' : 'off') +
        '   ·   Browser ' + (browser ? 'available' : 'off');
      field('root').textContent = visible(root);
      form.hidden = !!turn;
      field('turn').hidden = !turn;
      const output = field('result');
      output.replaceChildren();
      offline = data.offline && typeof data.offline.id === 'string' ? data.offline : null;
      const waiting = ['downloading', 'checking'].includes(setup.state) ||
        (!models.length && setup.state === 'external');
      if (!turn) {
        // Remember an explicit selection or the model this draft was
        // composed for, even if a later status omits it. Never substitute
        // another model or mode without an explicit choice.
        const before = model.value;
        const wanted = picked || (goal.value.trim() ? before : '');
        const unavailable = wanted && wanted !== offline?.id && !models.includes(wanted);
        if (unavailable) picked = wanted;
        const fallback = models.includes(data.model) ? data.model : models[0];
        const selection = unavailable ? '' : wanted || (models.includes(before) && before)
          || fallback || (offline && !waiting ? offline.id : '');
        model.replaceChildren();
        for (const name of models) {
          const option = document.createElement('option');
          option.textContent = option.value = name;
          model.append(option);
        }
        if (!models.length || unavailable) {
          const option = document.createElement('option');
          option.textContent = unavailable ? 'Selection unavailable · choose again' : 'No local models installed';
          option.disabled = true;
          option.value = '';
          model.append(option);
        }
        if (offline) {
          const option = document.createElement('option');
          option.textContent = offline.label;
          option.value = offline.id;
          model.append(option);
        }
        choices = models.length + (offline ? 1 : 0);
        model.value = selection;
        offlineHint();
        field('status').textContent = unavailable ? 'Selection unavailable · choose again'
          : offline && model.value === offline.id ? 'File actions only · no model'
          : models.length ? 'Ready to plan' : 'Waiting for a local model';
        if (waiting) timer = setTimeout(() => request('status'), 3000);
        return;
      }

      const {phase, tool, step, result} = turn;
      const review = phase === 'review', done = phase === 'done';
      const label = {review: 'Review step ', result: 'Result of step '};
      if (!['review', 'result', 'done'].includes(phase)) throw new Error('Unknown agent state.');
      field('status').textContent = done ? outcomes[turn.outcome] || 'Finished' : label[phase] + step;
      field('context').textContent = (offline && turn.model === offline.id ? offline.label : turn.model) +
        ' · ' + visible(turn.goal);
      field('answer').textContent = visible(turn.answer || '');
      field('action').hidden = done;
      field('tool').textContent = tool || '';
      const args = turn.arguments || {};
      const effects = {
        file_read: 'Read the current text. This step does not edit it.',
        file_mkdir: 'Create one new folder. An existing name blocks this step.',
        file_copy: 'Read the source when you approve, then copy it. An existing destination blocks the copy.',
        file_move: 'Move the file and remove its original name. Agent checks the source revision first and refuses to overwrite a destination.',
        file_write: args.revision ? 'Replace the file only if its content still matches the reviewed revision.'
          : 'Create a new text file. An existing name blocks this step.',
        file_replace: 'Replace one matching passage only if the file still matches the reviewed revision.',
        file_trash: 'Remove this revision from its folder and keep a copy in Agent Trash.',
      };
      field('effect').textContent = review ? effects[tool] || '' : '';
      // A result object alone is insufficient. Failed checks can also include tool output.
      const proof = turn.verification;
      const checked = (phase === 'result' || (done && turn.outcome === 'complete')) &&
        ['file_copy', 'file_move'].includes(tool) && Number.isSafeInteger(proof?.size) &&
        proof.size >= 0 && /^[0-9a-f]{64}$/.test(proof.revision);
      field('proof').hidden = !checked;
      field('proof-path').textContent = checked ? visible(args.path) + ' → ' + visible(args.destination) : '';
      field('proof-check').textContent = checked ? proof.size + (proof.size === 1 ? ' byte' : ' bytes') + ' matched the source. ' +
        (tool === 'file_copy' ? 'The original was unchanged.' : 'The original name was free.') : '';
      field('proof-hash').textContent = checked ? 'SHA-256  ' + proof.revision : '';
      field('target').hidden = !turn.target;
      field('target').textContent = turn.target ? 'Page and control from the browser\n' + json(turn.target) : '';
      field('arguments').textContent = done ? '' : json(turn.arguments || {});
      field('arguments').scrollTop = 0;
      // Destructive file edits always show a bounded before-and-after diff.
      const change = review ? turn.preview : null;
      field('preview').hidden = !change;
      const lines = n => n + (n === 1 ? ' line' : ' lines');
      field('impact').textContent = change
        ? 'Change to ' + visible(change.path) + ' · ' + lines(change.deleted_lines) + ' deleted, ' +
          lines(change.added_lines) + ' added (' + change.before_bytes + ' → ' + change.after_bytes + ' bytes). ' +
          change.backup + (change.coverage === 'partial' ? ' Only the beginning of this file reached the planner.' : '')
        : '';
      field('diff').textContent = change ? visible(change.diff) || '(no textual change)' : '';
      undo.hidden = review || !turn.undo;
      if (result && !review) {
        const {png, ...details} = result;
        if (png) {
          const image = document.createElement('div');
          output.append(image);
          preview(image, png);
        }
        if (Object.keys(details).length) {
          const text = document.createElement('pre');
          text.textContent = json(details);
          text.tabIndex = 0;
          if (checked) {
            const raw = document.createElement('details');
            const summary = document.createElement('summary');
            summary.textContent = 'Tool output';
            raw.append(summary);
            raw.append(text);
            output.append(raw);
            if (details.warning) {
              const warning = document.createElement('p');
              warning.textContent = visible(details.warning);
              output.append(warning);
            }
          } else output.append(text);
        }
      }
      field('note').textContent = review ? 'Approval runs this step once.'
        : done ? ''
        : turn.routed && turn.routed !== 'summarize'
          ? 'Next step proposes the next fixed file action from your request. You’ll review it before it runs.'
        : 'Next step asks the model for a proposal. You’ll review it before it runs.';
      if (review && change && change.deleted_lines > 0) {
        field('note').textContent = 'This step deletes ' + lines(change.deleted_lines) +
          '. Check the diff. ' + (tool === 'file_trash'
            ? 'Restore from Trash requires a free original name.'
            : 'Undo checks that the edited version is still in place.');
      }
      if (review && turn.routed) {
        field('note').textContent += ' Your request sets the action. The model did not choose it.';
      }
      if (review && ['file_move', 'file_copy'].includes(tool)) {
        field('note').textContent += ' Afterward, Agent checks the destination bytes and the original path.';
      }
      if (turn.routed === 'folder_copy' && tool === 'file_mkdir' && review) {
        field('note').textContent += ' The copy needs a separate approval.';
      }
      if (!done && (step > 1 || phase === 'result')) {
        field('note').textContent += turn.routed === 'folder_copy'
          ? ' Cancel keeps the folder you created.' : ' Cancel leaves completed steps in place.';
      }
      if (review && turn.target) {
        field('note').textContent = 'Check this page and control. Sites can receive text immediately, and clicks may submit forms.';
      }
      if (review && tool.startsWith('desktop_')) {
        field('note').textContent = 'Check the guest screen and keyboard focus. This action can affect other guest apps.';
      }
      allow.textContent = ({file_copy: 'Allow copy', file_mkdir: 'Create folder', file_move: 'Allow move',
        file_read: 'Allow read', file_trash: 'Move to Trash', file_replace: 'Allow edit',
        file_write: args.revision ? 'Allow edit' : 'Create file'})[tool] || 'Allow step';
      allow.hidden = !review;
      next.hidden = phase !== 'result';
      cancel.textContent = done ? 'New goal' : 'Cancel';
    }

    const messages = {
      'setup-retry': 'Restarting helper setup…', 'setup-cancel': 'Stopping setup…',
      status: 'Checking local agent…', plan: 'Planning locally…', approve: 'Running this step…',
      next: 'Planning the next step…', cancel: 'Clearing goal…',
      trash: 'Loading Trash…', restore: 'Restoring from Trash…', undo: 'Undoing edit…',
    };
    async function request(action, body = {}) {
      // Read-only actions may run while stale. Anything that changes files waits for a refresh.
      if (!current() || busy || (stale && !['status', 'trash'].includes(action))) return;
      clearTimeout(timer);
      busy = true;
      polling = action === 'status';
      controls();
      field('status').textContent = messages[action];
      field('error').textContent = '';
      try {
        const data = await api('agent/' + action, body);
        if (!current()) return;
        // A status refresh can show another device's active turn. Closing
        // that turn must not discard an unsent draft composed in this tab.
        if (action === 'plan' && data.turn) goal.value = template = '';
        show(data);
        stale = false;
      } catch (err) {
        if (!current()) return;
        // A rejected proposal cannot have run a tool. Let the operator
        // correct an unsupported file-only request without reloading the form.
        // Uncertain responses and any tool action still require a refresh.
        stale = !(action === 'plan' && err.status === 400 && err.uncertain === false);
        field('status').textContent = stale ? 'Refresh to check the current step' : 'Review the request';
        field('error').textContent = err.message;
      } finally {
        busy = polling = false;
        if (current()) controls();
      }
    }

    form.addEventListener('input', controls);
    model.addEventListener('change', () => {
      picked = model.value;
      offlineHint();
      field('status').textContent = model.value === offline?.id ? 'File actions only · no model'
        : model.value ? 'Ready to plan' : 'Waiting for a local model';
      controls();
    });
    form.addEventListener('submit', event => {
      event.preventDefault();
      if (!plan.disabled) request('plan', {goal: goal.value.trim(), model: model.value});
    });
    refresh.addEventListener('click', () => request('status'));
    field('setup-retry').addEventListener('click', () => request('setup-retry'));
    field('setup-cancel').addEventListener('click', () => {
      if (confirm('Stop helper setup? This also cancels a shared Library download.')) request('setup-cancel');
    });
    trashOpen.addEventListener('click', () => {
      if (!trashOpen.disabled) request('trash');
    });
    field('trash-close').addEventListener('click', () => { field('trash').hidden = true });
    undo.addEventListener('click', () => {
      if (!undo.disabled) request('undo', {ticket: turn.undo.ticket, revision: turn.undo.revision});
    });
    lastUndo.addEventListener('click', () => {
      if (!lastUndo.disabled) request('undo', {ticket: last.undo.ticket, revision: last.undo.revision});
    });
    allow.addEventListener('click', () => {
      if (!allow.disabled) request('approve', {id: turn.id});
    });
    next.addEventListener('click', () => {
      if (!next.disabled) request('next', {id: turn.id});
    });
    cancel.addEventListener('click', () => {
      if (!cancel.disabled) request('cancel', {id: turn.id});
    });
    function cleanup() {
      // A close event from an earlier dialog can arrive after this one
      // has opened. Only tear down the form that actually closed.
      if (dialog.open && panel.isConnected) {
        dialog.addEventListener('close', cleanup, {once: true});
        return;
      }
      clearTimeout(timer);
      panel.remove();
    }
    dialog.addEventListener('close', cleanup, {once: true});
    request('status');
  });
})();
