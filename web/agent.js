'use strict';

(() => {
  const link = document.createElement('button');
  link.type = 'button';
  link.id = 'agent-open';
  link.title = 'Local agent';
  link.setAttribute('aria-label', link.title);
  link.setAttribute('aria-haspopup', 'dialog');
  link.innerHTML = icon('magic') + '<span>Agent</span>';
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
  const json = value => JSON.stringify(value, null, 2).replace(
    /[\u061c\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff]/g,
    ch => '\\u' + ch.charCodeAt(0).toString(16).padStart(4, '0'));

  link.addEventListener('click', () => {
    modal('Local agent', `
      <section id="agent-panel">
        <div class="line">
          <strong id="agent-status" role="status"></strong>
          <span class="spacer"></span>
          <button id="agent-refresh" type="button" aria-label="Refresh agent status" title="Refresh status">${icon('refresh')}</button>
        </div>
        <div id="agent-info" hidden>
          <div class="line"><strong id="agent-setup"></strong>
            <progress id="agent-progress" aria-label="Qwen download" max="100" hidden></progress></div>
          <small id="agent-message"></small>
          <small id="agent-tools"></small>
          <small>Agent folder <bdi id="agent-root"></bdi></small>
        </div>
        <form id="agent-form" autocomplete="off" hidden>
          <label for="agent-model">Local model</label>
          <select id="agent-model"></select>
          <label for="agent-goal">What would you like to do?</label>
          <textarea id="agent-goal" rows="3" maxlength="900" placeholder="Find my meeting notes in the agent folder and summarize them."></textarea>
          <small>Review each step before it runs.</small>
          <div class="line"><span class="spacer"></span>
            <button id="agent-plan" type="submit" class="primary">Propose step</button></div>
        </form>
        <div id="agent-turn" hidden>
          <small id="agent-context"></small>
          <p id="agent-answer"></p>
          <div id="agent-action">
            <strong id="agent-tool"></strong>
            <pre id="agent-target" aria-label="Target from the last page read" tabindex="0" hidden></pre>
            <pre id="agent-arguments" aria-label="Exact tool arguments" tabindex="0"></pre>
          </div>
          <div id="agent-result"></div>
          <small id="agent-note"></small>
          <div class="line">
            <button id="agent-cancel" type="button">Cancel</button>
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
    let turn = null, busy = false, stale = false, timer;
    const current = () => dialog.open && panel.isConnected;

    function controls() {
      refresh.disabled = busy;
      const blocked = busy || stale;
      model.disabled = blocked || !model.value;
      goal.disabled = busy;
      plan.disabled = blocked || !!turn || !model.value || !goal.value.trim();
      cancel.disabled = blocked || !turn;
      allow.disabled = blocked || turn?.phase !== 'review' || !turn.id || !turn.tool || !turn.arguments;
      next.disabled = blocked || turn?.phase !== 'result';
    }

    function show(data) {
      const {setup, models, root, desktop, browser} = data;
      turn = data.turn;
      field('info').hidden = false;
      field('setup').textContent = 'Qwen helper · ' + setup.state;
      field('message').textContent = setup.message;
      const progress = field('progress');
      progress.hidden = setup.state !== 'downloading';
      if (Number.isFinite(setup.progress)) progress.value = setup.progress;
      else progress.removeAttribute('value');
      field('tools').textContent = 'Desktop ' + (desktop ? 'available' : 'off') +
        '   ·   Browser ' + (browser ? 'available' : 'off');
      field('root').textContent = root;
      form.hidden = !!turn;
      field('turn').hidden = !turn;
      const output = field('result');
      output.replaceChildren();
      if (!turn) {
        const selection = models.includes(model.value) ? model.value : data.model;
        model.replaceChildren();
        for (const name of models) {
          const option = document.createElement('option');
          option.textContent = option.value = name;
          model.append(option);
        }
        if (!models.length) {
          const option = document.createElement('option');
          option.textContent = 'No local models installed';
          option.value = '';
          model.append(option);
        }
        model.value = models.includes(selection) ? selection : models[0] || '';
        field('status').textContent = models.length ? 'Ready to plan' : 'Waiting for a local model';
        if (!models.length && ['downloading', 'checking', 'external'].includes(setup.state)) {
          timer = setTimeout(() => request('status'), 3000);
        }
        return;
      }

      const {phase, tool, step, result} = turn;
      const review = phase === 'review', done = phase === 'done';
      const label = {review: 'Review step ', result: 'Result of step ', done: 'Complete'};
      if (!['review', 'result', 'done'].includes(phase)) throw new Error('Unknown agent state.');
      field('status').textContent = label[phase] + (done ? '' : step);
      field('context').textContent = turn.model + ' · ' + turn.goal;
      field('answer').textContent = turn.answer || '';
      field('action').hidden = done;
      field('tool').textContent = tool || '';
      field('target').hidden = !turn.target;
      field('target').textContent = turn.target ? 'Page and control from the browser\n' + json(turn.target) : '';
      field('arguments').textContent = done ? '' : json(turn.arguments || {});
      field('arguments').scrollTop = 0;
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
          output.append(text);
        }
      }
      field('note').textContent = review ? 'Check the tool and its arguments. Allow runs this step once.'
        : done ? '' : 'Next step asks the model for a proposal. You’ll review it before it runs.';
      if (review && turn.target) {
        field('note').textContent = 'Check this page and control. Sites can receive text immediately, and clicks may submit forms.';
      }
      if (review && tool.startsWith('desktop_')) {
        field('note').textContent = 'Check the guest screen and keyboard focus. This action can affect other guest apps.';
      }
      allow.hidden = !review;
      next.hidden = phase !== 'result';
      cancel.textContent = done ? 'New goal' : 'Cancel';
    }

    const messages = {
      status: 'Checking local agent…', plan: 'Planning locally…', approve: 'Running this step…',
      next: 'Planning the next step…', cancel: 'Clearing goal…',
    };
    async function request(action, body = {}) {
      if (!current() || busy || (stale && action !== 'status')) return;
      clearTimeout(timer);
      busy = true;
      controls();
      field('status').textContent = messages[action];
      field('error').textContent = '';
      try {
        const data = await api('agent/' + action, body);
        if (!current()) return;
        if (action === 'cancel') goal.value = '';
        show(data);
        stale = false;
      } catch (err) {
        if (!current()) return;
        // A failed response may follow a successful execution. Never replay it.
        stale = true;
        field('status').textContent = 'Refresh to check the current step';
        field('error').textContent = err.message;
      } finally {
        busy = false;
        if (current()) controls();
      }
    }

    form.addEventListener('input', controls);
    form.addEventListener('submit', event => {
      event.preventDefault();
      if (!plan.disabled) request('plan', {goal: goal.value.trim(), model: model.value});
    });
    refresh.addEventListener('click', () => request('status'));
    allow.addEventListener('click', () => {
      if (!allow.disabled) request('approve', {id: turn.id});
    });
    next.addEventListener('click', () => {
      if (!next.disabled) request('next', {id: turn.id});
    });
    cancel.addEventListener('click', () => {
      if (!cancel.disabled) request('cancel', {id: turn.id});
    });
    dialog.addEventListener('close', () => {
      clearTimeout(timer);
      panel.remove();
    }, {once: true});
    request('status');
  });
})();
