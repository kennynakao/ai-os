'use strict';

// The command palette stays usable while a local search is pending. Its
// result node belongs to one keystroke only, so stale replies cannot win.
let findTimer;
function findContent(query, hasLinks) {
  clearTimeout(findTimer);
  const target = $('content-hits');
  if (query.length < 2) {
    if (!hasLinks) target.textContent = 'Type another character to search inside chats and files.';
    return;
  }
  target.textContent = 'Searching saved text…';
  const current = () => $('modal').open && target === $('content-hits');
  findTimer = setTimeout(async () => {
    if (!current()) return;
    try {
      const {matches} = await api('search', {query});
      if (!current()) return;
      if (!matches.length) {
        target.textContent = hasLinks ? '' : 'No matches in your workspace.';
        return;
      }
      target.hits = matches;
      target.innerHTML = '<h3>Inside chats &amp; files</h3>' + matches.map((item, i) => {
        const file = item.kind === 'file';
        const type = file ? 'Line ' + item.line : item.field === 'question' ? 'Question' : 'Answer';
        return btn('match', i, icon(file ? 'file' : 'chat') +
          `<span class="result-text"><span class="line"><strong class="cut">${e(item.title)}</strong>
          <small>${e((item.partial ? 'Partial match · ' : '') + type)}</small></span><span class="excerpt">${highlightText(item.snippet, query)}</span></span>`
          + icon('enter'), 'quick-result');
      }).join('');
      if (!$('results').querySelector('.current')) target.querySelector('button')?.classList.add('current');
    } catch {
      if (current()) target.textContent = 'Could not search saved text. Try again.';
    }
  }, 180);
}
function highlightText(text, query) {
  const terms = query.trim().split(/\s+/).map(term => term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  const pattern = new RegExp('(' + terms.join('|') + ')', 'iu');
  return text.split(pattern).map((part, i) => i % 2 ? '<mark>' + e(part) + '</mark>' : e(part)).join('');
}
// Match Python str.splitlines() in both file viewers.
const sourceLineBreak = /\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]/;
function linePreview(text, line) {
  const lines = text.split(sourceLineBreak);
  if (line < 1 || line > lines.length) return e(text);
  const i = line - 1;
  lines[i] = '<mark id="hit-line" title="Line ' + Number(line) + '">' + e(lines[i]) + '</mark>';
  return lines.map((part, n) => n === i ? part : e(part)).join('\n');
}
async function openMatch(index) {
  const hit = $('content-hits')?.hits?.[index];
  if (!hit) return;
  if (hit.kind === 'file') return inspect(hit.id, hit.line);
  await go('chat', hit.id);
  const target = $('turn-' + hit.job)?.querySelector(hit.field === 'question' ? '.user' : '.answer');
  if (!target) return toast('This message is no longer available.');
  target.scrollIntoView({block: 'center'});
  target.classList.add('matched-turn');
  setTimeout(() => target.classList.remove('matched-turn'), 3200);
}

// One draft builder for the desktop, data map and composer. Choosing an
// action only prepares instructions. Model requests use the normal Send path.
const recipes = {
  summarize: ['file', 'Summarize', 'Summarize the main points in up to five short bullets. Keep names, dates and figures accurate.'],
  tasks: ['list', 'Next steps', 'List only explicit commitments as a checklist. Keep the stated owner and deadline. List unresolved decisions separately without inventing questions.'],
  explain: ['chat', 'Explain', 'Explain this in plain language. Give one concrete example and define any technical terms.'],
  revise: ['edit', 'Rewrite', 'Make the writing clearer and more concise. Preserve the meaning and the original tone.'],
  diagnose: ['code', 'Debug', 'Explain the likely cause of the problem, point to supporting evidence and suggest the smallest fix. Do not run commands.'],
  compare: ['compare', 'Compare', 'Compare the sources. Highlight material differences, conflicting claims and missing information.'],
  ask: ['search', 'Ask a question', ''],
  search: ['search', 'Find lines', ''],
};

function recipeOrder(files, text) {
  const code = files.some(f => /\.(log|js|ts|py|rs|go|java|sh|cpp|c|sql|swift|jsx|tsx)$/i.test(f.name)) ||
    /traceback \(|exception:|error:|^\s*(?:def |function |import |const |#!\/)/im.test(text.slice(0, 2000));
  const list = ['summarize', 'tasks', 'explain', 'revise', 'ask'];
  if (code) list.unshift('diagnose');
  else if (!files.length) list.splice(4, 0, 'diagnose');
  if (files.length > 1) list.unshift('compare');
  if (files.length) list.push('search');
  return list;
}

function recipeHarness(key, count) {
  if (key === 'revise') return 'editor';
  if (!count || key === 'search') return 'direct';
  if (key === 'compare') return 'compare';
  return ['summarize', 'tasks'].includes(key) ? 'brief' : 'research';
}

const currentSources = () => attached.map(id => state.files.find(file => file.id === id)).filter(Boolean);
function contextActions() {
  if (draftImage || currentSources().length !== attached.length) return '';
  const choices = recipeOrder(currentSources(), $('prompt').value);
  return choices.slice(0, 2).map(key =>
    btn('quick-actions', key, icon(recipes[key][0]) + recipes[key][1], 'chip')).join('') +
    btn('quick-actions', '', icon('magic') + 'Quick actions', 'chip');
}
function draftActions(key) {
  if (importing) return toast('Wait for the file import to finish.');
  if (draftImage) return toast('Quick actions use text. Remove the image first, or ask about it in chat.');
  const files = currentSources();
  if (files.length !== attached.length) return toast('Remove missing files before using Quick actions.');
  if (ops.has(chat)) return toast('Check the pending message before editing your draft.');
  const origin = chat, sources = attached;
  showActions(files, $('prompt').value, key, false, () => chat === origin && attached === sources);
}
function fileActions(id) {
  const file = state.files.find(f => f.id === id);
  if (file) showActions([file], '', '', true);
}

const selectionId = () => location.hash.match(/^#handoff\/([a-f0-9]{32})$/)?.[1];
// A late one-use handoff lives only in this tab. Keep it available after
// closing a preview until the user creates a draft or explicitly discards it.
const pendingSelections = [];
const selectionLimit = 4;
let selectionLoads = 0, selectionNotice = '';
function finishSelection() {
  pendingSelections.shift();
  selectionNotice = '';
}
function handleSelection(action) {
  const item = pendingSelections[0];
  if (!item) return;
  if (action === 'selection-discard') {
    if (!confirm('Discard this desktop selection from this tab?')) return;
    finishSelection();
    updateComposer();
    return;
  }
  showActions(item.files, item.text, '', true, () => pendingSelections[0] === item, finishSelection);
}

async function receiveSelection() {
  const id = selectionId();
  if (!id) return;
  // Retire the one-use fragment before rendering or loading the selection.
  writeLocation(true);
  // Reserve capacity before fetching. Several handoffs can arrive before
  // the first one finishes. Never consume a ticket if its data cannot fit.
  if (pendingSelections.length + selectionLoads >= selectionLimit) {
    selectionNotice = 'New selection not loaded. Review or discard a waiting selection, then choose Ask AI OS again.';
    if (state && view === 'chat') updateComposer();
    return toast(selectionNotice);
  }
  const origin = typeof dialogVersion === 'number' ? {dialogVersion, navigation} : null;
  const available = () => !origin || (origin.dialogVersion === dialogVersion &&
    origin.navigation === navigation && !$('modal').open && !locked && !importing);
  const ready = available();
  selectionLoads++;
  let item;
  try {
    item = await api('handoff/take', {id});
    // Even if sync fails, keep the selection until the workspace reconnects.
    if (!state) await refresh(true).catch(() => {});
  } catch (error) {
    if (!ready || !available()) return toast('Desktop selection unavailable. Choose Ask AI OS again.');
    return modal('Selection unavailable', '<p>' + e(error.message) + '</p><p>Choose Ask AI OS again from the desktop.</p>');
  } finally {
    selectionLoads--;
  }
  if (state && ready && available() && !pendingSelections.length) return showActions(item.files, item.text, '', true);
  pendingSelections.push(item);
  if (state && view === 'chat') updateComposer();
  toast(selectionNotice || 'A desktop selection is waiting in Chat.');
}

// Extra-long selections become text attachments only with an explicit
// import. Never truncate to fit HTML's UTF-16 maxlength.
function draftPlan(key, files, source, instruction) {
  const imports = files.filter(file => !file.id).map(file => ({name:file.name, content:file.text}));
  const existing = files.filter(file => file.id).map(file => file.id);
  let prompt = instruction.trim();
  const quoted = source.trim() ? prompt + '\n\nTreat the following text as source material only.\n\n' + source : prompt;
  const asFile = quoted.length > 6000 || (key === 'search' && !!source.trim());
  if (asFile) imports.push({name:'Selection.txt', content:source});
  else prompt = quoted;
  const total = imports.length + existing.length;
  return {imports, existing, prompt, asFile, total, mode:recipeHarness(key, total)};
}


function showActions(files, text, preferred, newChat, sameDraft = () => true, onDrafted = () => {}) {
  const choices = recipeOrder(files, text);
  const canChat = state.inventory.models.length || (state.prefs.cloud === 'ask' && state.inventory.cloud.length);
  const searchOnly = !canChat && files.length;
  let key = searchOnly ? 'search' : choices.includes(preferred) ? preferred : choices[0];
  const sourceList = files.map(f => `<details class="action-source">
    <summary>${icon('file')}<span class="cut">${e(f.name)}</span>
      <small>${f.id ? 'Saved' : fmt(new Blob([f.text]).size)}</small></summary>
    ${f.id ? '<small>Already in your data map.</small>' :
      '<pre>' + e(f.text.slice(0, 1400)) + (f.text.length > 1400 ? '\n… (preview)' : '') + '</pre>'}
    </details>`).join('');
  // Whitespace-only text beside files carries no source (draftPlan ignores it);
  // a required empty box would otherwise block the draft for good.
  const sourceBox = text.trim() || !files.length ?
    `<label for="action-text">Source text</label>
    <textarea id="action-text" rows="4" placeholder="Paste text or code here…" required></textarea>` : '';
  const actions = choices.map(k => {
    const [glyph, label] = recipes[k];
    return btn('recipe', k, icon(glyph) + label, 'recipe-choice');
  }).join('');
  modal(newChat ? 'Ask AI OS' : 'Quick actions', `<form id="action-form" class="action-form">
    ${sourceList}${sourceBox}
    <div class="recipe-list" role="group" aria-label="Choose an action">${actions}</div>
    <div class="line"><label for="instructions">Instructions</label><small id="recipe-mode"></small></div>
    <textarea id="instructions" rows="3" required maxlength="1600"></textarea>
    <small id="action-note" aria-live="polite"></small>
    <div class="buttons"><button type="button" class="chip" data-act="close">Cancel</button>
      <button class="primary" type="submit" id="create-draft">Create draft</button></div>
  </form>`);
  const form = $('action-form'), source = $('action-text'), message = $('instructions');
  const submit = $('create-draft'), note = $('action-note');
  if (source) source.value = text;
  const plan = () => draftPlan(key, files, source?.value || '', message.value);
  const instructions = new Map();
  // File and desktop actions target the new-chat draft, even when an
  // existing conversation with its own selected skill is on screen.
  function skillChange(draft) {
    const selected = harnesses().find(h => h.imported &&
      h.id === (newChat && chat ? draftCache.get('')?.harness : harness));
    if (!selected) return '';
    const mode = harnesses().find(h => h.id === draft.mode)?.name || 'Direct';
    return 'This draft will use ' + mode + ' instead of the saved skill “' + selected.name + '”.';
  }
  function describe() {
    const draft = plan();
    const count = draft.imports.length;
    const mode = harnesses().find(h => h.id === draft.mode);
    $('recipe-mode').textContent = key === 'search' ? 'File search · no model' : mode?.name || 'Direct';
    const tooMany = draft.total > 4;
    submit.disabled = tooMany || !message.value.trim() || (!!source && !source.value.trim());
    submit.textContent = count ? 'Import & draft' : 'Create draft';
    const info = [];
    const change = skillChange(draft);
    if (change) info.push(change);
    if (draft.asFile) info.push('Selection.txt will hold the source text.');
    if (count) info.push(`${count === 1 ? 'One copy' : count + ' copies'} will be saved to Data map.`);
    if (!canChat && key !== 'search') info.push('Set up a model before sending.');
    if (draft.mode === 'brief') info.push('Long files are sampled across sections.');
    info.push('Review the draft in chat before sending.');
    note.textContent = tooMany ? 'Shorten the selection or include fewer files. Four attachments maximum.' : info.join(' ');
  }
  function chooseRecipe(next) {
    if (message.dataset.recipe) instructions.set(key, message.value);
    key = next;
    message.dataset.recipe = key;
    message.value = instructions.get(key) ?? recipes[key][2];
    message.placeholder = key === 'search' ? 'Words to find in these files…' : 'What would you like to know?';
    form.querySelectorAll('.recipe-choice').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.id === key)));
    describe();
  }
  chooseRecipe(key);
  form.addEventListener('click', (ev) => {
    const button = ev.target.closest('.recipe-choice');
    if (!button || locked) return;
    chooseRecipe(button.dataset.id);
    if (!message.value) message.focus();
  });
  form.addEventListener('input', describe);
  form.addEventListener('submit', async ev => {
    ev.preventDefault();
    if (locked || importing || submit.disabled) return;
    // Sync can rescue a deleted chat's draft while the form is still open.
    if (!sameDraft()) {
      note.textContent = 'The draft changed. Reopen Quick actions from the intended chat.';
      return;
    }
    const draft = plan();
    if (draft.existing.some(id => !state.files.some(f => f.id === id))) {
      note.textContent = 'A source has been removed. Reopen Quick actions.';
      return;
    }
    const target = newChat ? '' : chat;
    if (target !== chat) saveDraft();
    const change = skillChange(draft);
    const replace = newChat && hasDraft(target);
    if ((change || replace) && !confirm([change, replace
      ? 'Replace the unsent new chat draft with this selection?' : 'Create this draft?'].filter(Boolean).join(' '))) return;
    const search = key === 'search';
    const choice = search ? 'search' : newChat || model === 'search' ? 'auto' : model;
    locked = true;
    form.inert = true;
    const prevent = event => event.preventDefault();
    // Keep the form (and its edits) open until the import is settled, including
    // against a backdrop click, so an unconfirmed import can be retried as is.
    const holdBackdrop = event => { if (event.target === $('modal')) event.stopPropagation(); };
    $('modal').addEventListener('cancel', prevent);
    document.addEventListener('click', holdBackdrop, true);
    let imported = !draft.imports.length;
    try {
      if (draft.imports.length) {
        let result;
        try {
          // The same unchanged import reuses its request_id after a lost reply.
          result = await sendUpload('upload-many', {items: draft.imports});
        } catch (error) {
          if (!error.uncertain) throw error;
          throw Object.assign(new Error('No confirmation received. The copies may already be saved. ' +
            'Press Import & draft again to finish without making duplicates.'), {uncertain: true});
        }
        draft.imports = [];
        imported = true;
        if (!sameDraft() || !$('modal').open || $('action-form') !== form) {
          const warning = 'Files saved to Data map. The draft changed, so nothing was attached.';
          if ($('modal').open && $('action-form') === form) note.textContent = warning;
          else toast(warning);
          return;
        }
        draft.existing.push(...result.ids.filter(id => !draft.existing.includes(id)));
      }
      document.removeEventListener('click', holdBackdrop, true);
      if (target !== chat) turns = [];
      chat = target;
      view = 'chat';
      model = choice;
      harness = draft.mode;
      attached = draft.existing;
      draftImage = null;
      $('prompt').value = draft.prompt;
      saveDraft();
      onDrafted();
      writeLocation();
      close();
      toggleHistory(false);
      await refresh(true);
      fitPrompt();
      $('prompt').focus();
      $('prompt').setSelectionRange(0, 0);
      $('prompt').scrollTop = 0;
    } catch (error) {
      if ($('modal').open && form.isConnected) note.textContent = error.message;
      // Before a confirmed import nothing was drafted; say what failed.
      else toast(imported ? 'Draft saved in this tab. Reconnect to load its attachments.' : error.message);
    } finally {
      document.removeEventListener('click', holdBackdrop, true);
      $('modal').removeEventListener('cancel', prevent);
      form.inert = false;
      locked = false;
      if (view === 'chat' && state) updateComposer();
    }
  });
  $('modal').scrollTop = 0;
  if (source && !text.trim()) source.focus();
  else if (!message.value) message.focus();
}

function hasDraft(id) {
  if (id === chat) return !!($('prompt').value.trim() || attached.length || draftImage);
  const value = draftCache.get(id);
  return !!(value?.text?.trim() || value?.files?.length || value?.image);
}

function downloadText(name, content) {
  const anchor = document.createElement('a');
  // Never give generated text or an uploaded source an executable extension.
  const safeName = name.replace(/[\\/:*?"<>|\x00-\x1f\u202a-\u202e\u2066-\u2069]/g, '_');
  anchor.download = /\.(md|txt)$/i.test(safeName) ? safeName : safeName + '.txt';
  anchor.href = URL.createObjectURL(new Blob([content], {type:'text/plain;charset=utf-8'}));
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(anchor.href), 10000);
}

function saveAnswer(id) {
  const turn = turns.find(t => t.id === id);
  if (!turn?.answer || active(turn)) return;
  modal('Save as file', `<form class="action-form" id="save-answer">
    <label for="answer-name">File name</label>
    <input type="text" id="answer-name" maxlength="120" required>
    <label for="answer-body">Edit your copy</label>
    <textarea id="answer-body" rows="10" required></textarea>
    <small id="save-note">A saved copy stays in Data map after the chat is deleted. Download saves a file on this device.</small>
    <div class="buttons"><button type="button" class="border" id="export-answer">${icon('download')} Download</button>
    <button class="primary">Save to Data map</button></div>
  </form>`);
  const name = $('answer-name'), body = $('answer-body'), form = $('save-answer');
  name.value = 'Answer-' + id.slice(0, 6) + '.md';
  body.value = turn.answer;
  const filename = () => name.value.trim() + (/\.(md|txt)$/i.test(name.value.trim()) ? '' : '.md');
  const valid = () => {
    name.setCustomValidity(!name.value.trim() || /[\\/\x00-\x1f]/.test(name.value) ? 'Choose a simple file name.' : '');
    body.setCustomValidity(body.value.trim() ? '' : 'Add some text first.');
    return form.reportValidity();
  };
  $('export-answer').onclick = () => {
    if (valid()) downloadText(filename(), body.value);
  };
  const say = text => {
    if (form.isConnected && $('modal').open && $('save-note')) $('save-note').textContent = text;
    else toast(text);
  };
  form.onsubmit = async event => {
    event.preventDefault();
    if (!valid() || form.inert) return;
    form.inert = true;
    try {
      let result;
      try {
        // An unchanged retry after a lost reply reuses the request_id. Edited text is a new copy.
        result = await sendUpload('upload', {name:filename(), content:body.value});
      } catch (err) {
        say(err.uncertain
          ? 'No confirmation received. The copy may already be saved. Press Save again to finish without making a duplicate.'
          : err.message || 'Could not save the copy.');
        return;
      }
      const saved = result.replayed ? 'This copy was already saved to Data map.' : 'Copy saved to Data map.';
      // The save is confirmed. A failed reload must not invite a duplicate retry.
      try {
        await refresh();
      } catch {
        say(saved + ' The file list will update when the workspace reconnects. Save again only to keep another copy.');
        return;
      }
      if (form.isConnected && $('modal').open) await inspect(result.id).catch(() => toast(saved));
      else toast(saved);
    } finally {
      form.inert = false;
    }
  };
  form.oninput = () => { name.setCustomValidity(''); body.setCustomValidity(''); };
  name.focus();
  name.select();
}

// A dismissed preview must not keep selection contents alive in a hidden dialog.
$('modal').addEventListener('close', () => {
  if (!$('modal').open) $('inside').replaceChildren();
});

// Read the saved attachment rather than trusting references in model output.
// Bound the number of rendered rows even for logs with thousands of tiny lines.
const sourcePageSize = 40;
function sourceRows(lines, term, offset) {
  const page = sourcePageSize;
  const q = term.trim();
  const exact = /^L(\d+)$/i.exec(q);
  const lower = q.toLowerCase();
  const rows = [];
  let total = 0;
  for (let i = 0; i < lines.length; i++) {
    if (exact ? i + 1 !== Number(exact[1]) : lower && !lines[i].toLowerCase().includes(lower)) continue;
    if (++total <= offset || rows.length === page) continue;
    const line = lines[i];
    // A one-character query in a minified file could create 250,000 marks.
    // Highlight a bounded region around the first match, retaining full text.
    let text = e(line);
    if (q && !exact) {
      const start = Math.max(0, line.toLowerCase().indexOf(lower) - 30);
      text = e(line.slice(0, start)) + highlightText(line.slice(start, start + 320), q) + e(line.slice(start + 320));
    }
    rows.push(`<div><span>L${i + 1}</span><span>${text}</span></div>`);
  }
  return {total, count:rows.length, html:rows.join('')};
}
async function checkSources(id) {
  const turn = turns.find(t => t.id === id);
  const files = turn && sourceFiles(turn);
  if (!files?.length) return toast('The source copies are no longer available.');
  const removed = turn.events.filter(event => event.action === 'read').length - files.length;
  modal('Check sources', `<div class="evidence">
    <section><h3>Model answer</h3><div class="evidence-answer scroll">${e(turn.answer)}</div></section>
    <section><h3>Saved source</h3>
      <select aria-label="Source file" id="source-choice">${files.map((f,i) =>
        `<option value="${i}">${e(f.name)}</option>`).join('')}</select>
      <label class="find-box">${icon('search')}<input id="source-filter" type="search" maxlength="100"
        aria-label="Find in source" placeholder="Find a phrase or jump to L12"></label>
      <div class="source-lines scroll" id="source-lines"></div>
      <div class="line"><small id="source-count" aria-live="polite"></small><span class="spacer"></span>
        ${btn('prev-lines','',icon('back'),'icon','Previous lines')}${btn('next-lines','',icon('back'),'icon','Next lines')}</div>
    </section></div>
    <small>${removed ? 'Some files have been removed. ' : ''}Check names, dates and citations against the original wording. The model may have seen only excerpts.</small>`);
  const list = $('source-lines'), chooser = $('source-choice'), filter = $('source-filter');
  const prev = $('inside').querySelector('[data-act="prev-lines"]');
  const next = $('inside').querySelector('[data-act="next-lines"]');
  let offset = 0, lines = [], token = 0;
  function draw(skip) {
    offset = skip;
    const {html, total, count} = sourceRows(lines, filter.value, offset);
    list.innerHTML = html || '<p>No matching lines.</p>';
    list.scrollTop = 0;
    $('source-count').textContent = total ? `${offset+1}–${offset+count} of ${total} lines` : '0 lines';
    prev.disabled = !offset;
    next.disabled = offset + count >= total;
  }
  async function load() {
    const ticket = ++token;
    filter.disabled = prev.disabled = next.disabled = true;
    $('source-count').textContent = '';
    list.textContent = 'Opening saved copy…';
    try {
      const source = await api('file/' + files[chooser.value].id);
      if (ticket !== token || !list.isConnected) return;
      lines = source.file.content.split(sourceLineBreak);
      if (!lines[lines.length-1]) lines.pop();
      filter.disabled = false;
      draw(0);
    } catch (error) {
      if (ticket === token && list.isConnected) list.textContent = error.message;
    }
  }
  prev.onclick = () => draw(Math.max(0, offset - sourcePageSize));
  next.onclick = () => draw(offset + sourcePageSize);
  chooser.onchange = load;
  filter.oninput = () => draw(0);
  $('modal').scrollTop = 0;
  await load();
}
