'use strict';

function skillEntry() {
  const count = harnesses().filter(h => h.imported).length;
  return '<div class="buttons skill-entry">' +
    btn('skill-add', '', icon('plus') + 'Install a skill', 'border') +
    (count ? btn('skill-list', '', 'Manage skills (' + count + ')', 'chip')
      : '<small>Paste a GitHub link or instructions</small>') + '</div>';
}

function skillDialog(title, body) {
  modal(title, '<div class="skill-screen">' + body + '<p role="alert" id="skill-alert" hidden></p></div>');
  $('modal').scrollTop = 0;
}

function skillImport(text) {
  skillDialog('Install a skill',
    '<form id="skill-import"><label for="skill-source">' +
    (text ? 'Paste the instructions or the contents of SKILL.md' : 'Public GitHub repository, folder or SKILL.md') +
    '</label>' + (text
      ? '<textarea id="skill-source" placeholder="# Plain English&#10;Use short sentences…" rows="7" required maxlength="65536"></textarea>'
      : '<input id="skill-source" autocomplete="off" spellcheck="false" placeholder="https://github.com/owner/skills" required maxlength="6144">') +
    '<small>' + (text ? 'This preview stays on this device.' : 'Preview contacts GitHub without signing in.') +
    ' Only instructions are imported. Scripts, tools and other files stay out.</small>' +
    '<div class="buttons"><button class="primary">Preview</button>' +
    btn(text ? 'skill-add' : 'skill-paste', '', text ? 'Use a GitHub link' : 'Paste text instead', 'chip') + '</div></form>');
  $('skill-source').focus();
  $('skill-import').onsubmit = ev => {
    ev.preventDefault();
    const value = $('skill-source').value;
    skillRequest('preview', text ? {content: value} : {link: value.trim()});
  };
}

function skillList() {
  const items = harnesses().filter(h => h.imported);
  skillDialog('Your skills', btn('skill-add', '', icon('plus') + 'Install a skill', 'border') +
    (items.length ? '<div class="panel">' + items.map(h =>
      '<div class="row"><div><strong>' + e(h.name) + '</strong><small>' + e(h.description) +
      ' · ' + e(h.id.slice(6, 16)) + '</small></div>' + btn('skill-inspect', h.id, 'Details', 'border') + '</div>'
    ).join('') + '</div>' : '<p>No skills installed yet.</p>'));
}

function skillPreview(result, installed) {
  if (result.choices) {
    skillDialog('Choose a skill',
      '<small>' + (result.total > result.choices.length ? 'Showing the first 200 results. Use a folder link to narrow the list.' :
        result.total + ' skills found. Choose one to review.') + '</small>' +
      '<input id="skill-filter" aria-label="Filter skills" placeholder="Filter by name…">' +
      '<div id="skill-results" class="panel"></div>' + btn('skill-add', '', 'Change link', 'border'));
    const filter = $('skill-filter');
    filter.oninput = () => {
      const query = filter.value.trim().toLowerCase();
      $('skill-results').innerHTML = result.choices.filter(c => c.path.toLowerCase().includes(query))
        .map(c => btn('skill-preview', c.link, icon('file') + '<span>' + e(c.path) + '</span>' + icon('chevron'), 'row'))
        .join('') || '<p>No matching skills.</p>';
    };
    filter.oninput();
    filter.focus();
    return;
  }
  const limit = state.compute?.economy ? 3000 : 8000;
  const count = [...result.content].length;
  skillDialog(installed ? 'Installed skill' : 'Review instructions',
    '<strong>' + e(result.name) + '</strong><small>' + e(result.source) +
    ' · SHA-256 ' + e(result.id.slice(6, 18)) + '</small>' +
    '<pre class="local-preview" tabindex="0">' + e(result.content) + '</pre>' +
    '<small>' + count.toLocaleString() + ' characters. ' +
    (count + 140 >= limit ? 'This is too long for the current local budget. Paste a shorter version for local chat. ' : '') +
    'When selected, these instructions go to the chat model with your question. Only use skills you trust. ' +
    'Scripts and companion files are unsupported.</small>' +
    '<div class="buttons">' + (installed ?
      btn('skill-use', result.id, model === 'search' ? 'Use with Auto' : 'Use in chat', 'primary') + btn('skill-remove', result.id, 'Remove', 'border') :
      btn('skill-install', result.ticket, 'Install skill', 'primary') + btn('close', '', 'Cancel', 'border')) + '</div>');
}

async function skillRequest(operation, body) {
  const target = $('skill-alert');
  if (!target || target.dataset.busy || !$('modal').open) return;
  const current = () => $('modal').open && target === $('skill-alert');
  target.dataset.busy = '1';
  target.hidden = false;
  target.textContent = operation === 'preview' && body.link ? 'Reading GitHub…' : 'Working…';
  const inputs = Array.from(target.parentElement.querySelectorAll('input,textarea,button:not([data-act="close"])'));
  inputs.forEach(control => control.disabled = true);
  try {
    const result = await api('skills/' + operation, body);
    if (operation === 'install' || operation === 'remove') {
      if (operation === 'remove' && harness === result.id) { harness = 'direct'; saveDraft(); }
      await refresh(true);
      if (!current()) return;
      if (operation === 'remove') return skillList();
      skillDialog('Skill installed', '<strong>' + e(result.name) + '</strong>' +
        '<small>Choose it from Skills in the chat box whenever you want to use it.</small>' +
        '<div class="buttons">' + btn('skill-use', result.id, model === 'search' ? 'Use with Auto' : 'Use in chat', 'primary') +
        btn('close', '', 'Done', 'border') + '</div>');
    } else if (current()) skillPreview(result, operation === 'inspect');
  } catch (err) {
    if (!current()) return;
    delete target.dataset.busy;
    target.textContent = err.message;
    inputs.forEach(control => control.disabled = false);
  }
}

function skillAction(action, id) {
  if (action === 'skill-add' || action === 'skill-paste') return skillImport(action === 'skill-paste');
  if (action === 'skill-use') {
    if (!harnesses().some(h => h.id === id && h.imported)) {
      close();
      return toast('Refresh the skill list and select a saved skill.');
    }
    if (model === 'search') model = 'auto';
    return pickHarness(id);
  }
  if (action === 'skill-list') return skillList();
  if (action === 'skill-preview') return skillRequest('preview', {link: id});
  if (action === 'skill-inspect') return skillRequest('inspect', {id});
  if (action === 'skill-install') return skillRequest('install', {ticket: id});
  if (action === 'skill-remove' && confirm('Remove this skill from the workspace? Existing conversations will stay.'))
    return skillRequest('remove', {id});
}
