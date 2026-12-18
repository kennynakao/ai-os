'use strict';

// A draft belongs to one conversation in this tab. The API sees only submitted messages.
const draftCache = new Map();
// Keep unsent text in this document only. A reload discards it.
function saveDraft() {
  draftCache.set(chat, { text: $('prompt').value, files: [...attached], image: draftImage, model, harness });
}
function discardDraft(id) {
  draftCache.delete(id);
}
// Unsent text whose conversation was deleted. Each stays in this tab, apart from
// any chat, until the writer copies it, moves it to a new chat or discards it.
// Several can wait at once; `orphan` is the one offered now (newest first).
const orphanQueue = [];
let orphan = null;
function syncOrphan() {
  orphan = orphanQueue[0] || null;
}
function dropOrphan(item) {
  const i = orphanQueue.indexOf(item);
  if (i >= 0) orphanQueue.splice(i, 1);
  syncOrphan();
}
function rescueDraft(id) {
  const value = id === chat
    ? { text: $('prompt').value, files: [...attached], image: draftImage, model, harness }
    : draftCache.get(id);
  draftCache.delete(id);
  const text = typeof value?.text === 'string' ? [...value.text].slice(0, 6000).join('') : '';
  const files = Array.isArray(value?.files) ? value.files.slice(0, 4) : [];
  if (!text.trim() && !files.length && !value?.image) return;
  // Never ask to replace: a declined prompt used to lose one of the drafts.
  orphanQueue.unshift({ text, files, image: value.image, model: value.model, harness: value.harness });
  syncOrphan();
  toast(id === chat ? 'This chat was deleted. Your unsent draft was kept below.'
    : 'A chat with an unsent draft was deleted. The draft was kept below.');
}
// Rescue drafts held in this tab for conversations that no longer exist,
// including ones in tabs of the history that are not open now.
function sweepDeleted(chats) {
  if (!Array.isArray(chats)) return;
  const known = new Set(chats.map((item) => item.id));
  const ids = new Set([...draftCache.keys(), ...ops.keys(), ...retryable.keys()]);
  for (const id of ids) {
    if (!id || id === chat || known.has(id)) continue;
    rescueDraft(id);
    ops.delete(id);
    retryable.delete(id);
  }
}
async function recoverDraft(choice) {
  const item = orphan;
  if (!item) return;
  if (choice === 'copy') {
    try {
      await navigator.clipboard.writeText(item.text);
      toast('Draft copied.');
    } catch {
      modal('Copy draft', '<textarea id="copy-draft" readonly rows="7">' + e(item.text) + '</textarea>');
      $('copy-draft').select();
    }
    return;
  }
  if (choice === 'discard') {
    if (!confirm('Discard the recovered draft? This cannot be undone.')) return;
    dropOrphan(item);
    return compose();
  }
  if (choice !== 'move') return;
  const opening = go('chat', '');
  const ticket = navigation;
  await opening;
  // The writer may have opened another conversation while this one loaded.
  if (ticket !== navigation || chat !== '' || view !== 'chat' || locked) return;
  if (!orphanQueue.includes(item)) return;
  if (($('prompt').value.trim() || attached.length || draftImage) &&
      !confirm('Replace the draft in the new chat with the recovered text?')) return;
  dropOrphan(item);
  $('prompt').value = item.text;
  attached = item.files;
  draftImage = item.image || null;
  if (typeof item.model === 'string') model = permittedSelection(item.model);
  if (typeof item.harness === 'string') harness = item.harness;
  compose();
  saveDraft();
  fitPrompt();
  $('prompt').focus();
}
function restoreDraft(id) {
  const value = draftCache.get(id);
  $('prompt').value = typeof value?.text === 'string' ? [...value.text].slice(0, 6000).join('') : '';
  draftImage = value?.image || null;
  attached = Array.isArray(value?.files) ? value.files.slice(0, 4) : [];
  model = typeof value?.model === 'string' ? permittedSelection(value.model) : 'auto';
  harness = typeof value?.harness === 'string' ? value.harness : 'direct';
  fitPrompt();
}
function fitPrompt() {
  const box = $('prompt');
  box.style.height = '';
  if (box.value) box.style.height = Math.max(48, box.scrollHeight) + 'px';
}
function locationView() {
  const match = location.hash.match(/^#(chat|activity|library|workflows|data|host|settings)(?:\/([a-f0-9]{32}))?$/);
  return match ? [match[1], match[1] === 'chat' ? match[2] || '' : undefined] : ['chat', ''];
}
function writeLocation(replace = false) {
  const hash = '#' + view + (view === 'chat' && chat ? '/' + chat : '');
  if (location.hash !== hash) window.history[replace ? 'replaceState' : 'pushState'](null, '', hash);
}
// Bumped by every navigation. Work that awaits go() compares it afterwards so a
// late reply cannot write into a conversation or view the writer has since left.
let navigation = 0;
async function go(k, c, fromBrowser = false) {
  if (locked) return;
  navigation++;
  close();
  toggleHistory(false);
  const switching = c !== undefined && c !== chat;
  if (switching) {
    saveDraft();
    chat = c;
    turns = [];
    // Unconfirmed until this chat's transcript arrives. Send stays disabled.
    shown = c ? null : '';
    revision = '';
    restoreDraft(c);
  }
  view = k;
  if (!fromBrowser) writeLocation();
  // Clear the old transcript now and show the destination title, even if sync is slow or fails.
  if (switching && state) render(true);
  await refresh(true);
  if (view === 'chat') {
    fitPrompt();
    $('prompt').focus({preventScroll: true});
  }
}
function conversations() {
  if (state?.chats) return state.chats;
  const recent = new Map();
  for (const job of state?.jobs || []) {
    if (job.kind === 'chat' && !recent.has(job.chat))
      recent.set(job.chat, {id: job.chat, title: job.title, updated: job.updated});
  }
  return Array.from(recent.values());
}
const matches = (value, query) => value.toLocaleLowerCase().includes(query.toLocaleLowerCase().trim());
function drawHistory() {
  const query = $('history-search').value;
  const rows = conversations().filter((entry) => matches(entry.title, query));
  const groups = new Map();
  const day = new Date();
  day.setHours(0,0,0,0);
  const week = new Date(day);
  week.setDate(week.getDate() - 6);
  for (const item of rows) {
    const updated = item.updated * 1000;
    const group = item.pinned ? 'Pinned' : updated >= +day ? 'Today' : updated >= +week ? 'Previous 6 days' : 'Earlier';
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group).push(item);
  }
  $('recent').innerHTML = Array.from(groups, ([group, entries]) =>
    `<h3>${e(group)}</h3>` + entries.map(({id, title, pinned}) =>
      `<div class="history-item ${id === chat && view === 'chat' ? 'chosen' : ''}">
      ${btn('chat',id,(pinned ? icon('pin') : '') + `<span class="cut">${e(title)}</span>`,'open-chat',title)}
      ${btn('manage-chat',id,icon('more'),'chat-options','Options for ' + title)}
      </div>`).join('')).join('') ||
      `<p>${query.trim() ? 'No matching chats.' : 'Your chats will appear here.'}</p>`;
}
function manageChat(id) {
  const item = conversations().find((entry) => entry.id === id);
  if (!item) return;
  modal('Chat options', `<form id="chat-title" data-id="${e(id)}">
    <label for="rename">Chat name</label>
    <div class="line"><input id="rename" type="text" value="${e(item.title)}" maxlength="100" required>
    <button class="primary">Save</button></div></form>
    <div class="buttons">${btn('pin-chat',id,icon('pin') + (item.pinned ? 'Unpin chat' : 'Pin chat'),'border')}
    ${btn('delete-chat',id,icon('trash') + 'Delete chat','delete')}</div>`);
  $('rename').select();
}
async function updateChat(id, change) {
  const version = dialogVersion;
  try {
    await api('chat', { id, ...change });
    if (version === dialogVersion) close();
    await refresh();
  } catch (err) {
    if (version !== dialogVersion) return toast(err.message || 'Could not update this chat.');
    throw err;
  }
}
const quickViews = [
  ['chat','Chat','chat'], ['library','Models & skills','library'], ['activity','Activity','pulse'],
  ['workflows','Workflows','workflow'], ['data','Data map','data'], ['settings','Settings','settings'], ['host','Environment','computer'],
];
const platformKey = /mac|iphone|ipad/i.test(navigator.platform) ? '⌘' : 'Ctrl';
function quickSearch() {
  toggleHistory(false);
  modal('Search workspace', `<label class="find-box">${icon('search')}<input id="query" type="search" autocomplete="off" aria-label="Search workspace" maxlength="160" placeholder="Search messages, files, models or actions…"></label>
    <div id="results" class="scroll"></div>
    <small class="key-help">↑ ↓ to move · Enter to open · Esc to close</small>`);
  quickResults('');
  $('query').focus();
}
function quickResults(query) {
  const local = state.inventory.models.filter(m => !draftImage || localVision(m));
  const cloud = state.inventory.cloud.filter(id => cloudProvider(id) && cloudAvailable(id) &&
    (!draftImage || cliProviders.includes(id)));
  const groups = [
    ['Actions', [['new','','New chat','plus'],
      ['open-agent','','File actions','folder','agent copy move rename verify'],
      ['quick-actions','','Quick actions','magic','summarize explain rewrite next steps notes code debug'],
      ['wf-draft','','Describe a workflow','magic','hooks automate desktop browser open apps'],
      ['skill-add','','Install a skill from GitHub','plus'], ['models','','Choose a model','layers'], ['harnesses','','Choose a skill or mode','harness','harness direct'],
      ['monitor','','Device Monitor','gauge','speed tokens tps thermal temperature memory ram performance display']]],
    ['Go to', quickViews.map(([id, label, glyph]) => ['tab',id,label,glyph,
      id === 'settings' ? 'cloud settings sign in sign-in accounts API keys' : ''])],
    ['Chats', conversations().map(({id,title,pinned}) => ['chat',id,title,pinned ? 'pin':'chat'])],
    ['Files', state.files.map(({id,name}) => ['file',id,name,'file'])],
    ['Installed models', local.map(({name}) => ['use',name,name,'layers'])],
    ['Cloud · asks before sending', cloud.map(id =>
      ['use',id,display(id),cliProviders.includes(id) ? 'code' : 'cloud',id])],
    ['Skills & modes', harnesses().map((h) => ['use-harness',h.id,h.name,'harness',h.skills.join(' ')])],
  ];
  const found = groups.map(([group,items]) => {
    const results = items.filter(([, , label, , keywords]) => matches(label + ' ' + (keywords || ''),query));
    if (!results.length) return '';
    return `<h3>${group}</h3>` + results.slice(0,query ? 20 : 5).map(([a,id,label,glyph]) =>
      btn(a,id,icon(glyph) + `<span class="cut">${e(label)}</span>` + icon('enter'),'quick-result')).join('');
  });
  const links = found.join('');
  $('results').innerHTML = links + '<div id="content-hits" aria-live="polite"></div>';
  findContent(query.trim(), !!links);
  $('results').scrollTop = 0;
  $('results').querySelector('button')?.classList.add('current');
}
function moveResult(ev) {
  if (!['ArrowDown','ArrowUp','Enter'].includes(ev.key) || ev.isComposing) return;
  ev.preventDefault();
  const results = Array.from($('results').querySelectorAll('button'));
  if (!results.length) return;
  const i = results.findIndex((item) => item.classList.contains('current'));
  if (ev.key === 'Enter') return results[i]?.click();
  const target = results[(i + (ev.key === 'ArrowDown' ? 1 : -1) + results.length) % results.length];
  results[i]?.classList.remove('current');
  target.classList.add('current');
  target.scrollIntoView({block:'nearest'});
}
function availableImageModels() {
  return [
    ...state.inventory.models.filter(localVision).map(m => m.name),
    ...cliProviders.filter(cloudAvailable),
  ];
}
function showModels() {
  const inv = state.inventory;
  const choices = (id, title, description, glyph) =>
    btn('use',id,icon(glyph)+`<div><strong>${e(title)}</strong><small>${e(description)}</small></div>`+
      (model === id ? icon('check') : ''),'row' + (model === id ? ' selected' : ''));
  const permitted = state.prefs.cloud === 'ask' && inv.cloud.length > 0;
  const cloudChoice = (id) => {
    const cli = cliProviders.includes(id);
    const hint = cli ? (id === 'codex-cli' ? 'CLI sign-in · Quick reply for short chats' : 'CLI sign-in · Supports streaming') : 'Separate API billing';
    return choices(id, display(id), [state.cloud_models[id], hint].filter(Boolean).join(' · '), cli ? 'code' : 'cloud');
  };
  if (draftImage) {
    const options = inv.models.filter(localVision).map(m => choices(m.name, m.name, 'On this device · Vision', 'layers'));
    if (permitted) options.push(...inv.cloud.filter(id => cliProviders.includes(id)).map(cloudChoice));
    modal('Choose an image model', '<p>Remove the image to see text-only models.</p>' +
      (options.length ? '<div class="choices">' + options.join('') + '</div>' :
        '<p>No image model is available. Set up a vision model or enable a signed-in CLI.</p>') +
      '<div class="buttons">' + btn('tab','library',icon('library')+'Manage models','border') +
      btn('tab','settings',icon('settings')+'Cloud settings','chip') + '</div>');
    return;
  }
  const suggestion = inv.models.find((item) => item.name === state.compute?.recommended);
  const auto = suggestion ? 'Prefers ' + suggestion.name + ' on this device.' : 'Uses an available model or searches attached files.';
  modal('Choose a model', `<div class="choices">
    ${choices('auto','Auto', auto + (permitted ? ' Cloud requests require approval.' : ''),'star')}
    ${inv.models.length ? '<h3>On this device</h3>' + inv.models.map((m) =>
      choices(m.name, m.name, modelInfo(m), 'layers')).join('') :
      '<p>' + (inv.online ? 'No local models installed.' : 'Ollama is offline.') + '</p>'}
    ${choices('search','File search','Find lines in attached text without a model.', 'search')}
    ${permitted ? '<h3>Cloud · asks before sending</h3>' + inv.cloud.map(cloudChoice).join('') : ''}
    </div><div class="buttons">${btn('tab','library',icon('library')+'Manage models','border')}
    ${btn('tab','settings',icon('settings')+'Cloud settings','chip')}</div>`);
}
function promptHint() {
  if (model === 'search') return 'What should I find in your files?';
  return ({
    brief: 'What should the brief focus on?',
    research: 'Ask about the sources you attach…',
    compare: 'What should I compare across these files?',
    editor: attached.length ? 'How should I revise your draft?' : 'Paste a draft to improve…',
  })[currentHarness().id] || (chat ? 'Ask a follow-up…' : 'Ask anything…');
}

let lastFooter = '';
function updateComposer() {
  if (!state) return;
  const task = turns.find(active);
  const needs = syncHarness();
  const local = state.inventory.models;
  const cloud = state.prefs.cloud === 'ask' ? state.inventory.cloud : [];
  const missing = model !== 'auto' && model !== 'search' && !local.some((m) => m.name === model) && !cloud.includes(model);
  const noModel = !local.length && !cloud.length && model === 'auto';
  const noRoute = noModel && !(attached.length && currentHarness().id === 'direct');
  $('send').disabled = locked || importing || !$('network').hidden || !!task || needs || noRoute || missing || !$('prompt').value.trim();
  $('prompt').readOnly = locked;
  const plan = state.compute;
  const localChoice = model === 'auto' ? plan?.recommended : model;
  const blocked = plan?.fits[localChoice]?.blocked;
  const localRequest = !cloud.includes(model) && model !== 'search' && (model !== 'auto' || local.length);
  const hold = plan && localRequest && (plan.paused || blocked || !localChoice);
  // Mirror router.decide: Auto leaves installed models for cloud only above LOCAL_LIMIT
  // code points (trimmed prompt plus each distinct file's chars, not bytes).
  const files = [...new Set(attached)].map((id) => state.files.find((f) => f.id === id));
  const gone = files.filter((f) => !f).length;
  const size = [...$('prompt').value.trim()].length + (currentHarness().chars || 0) +
    files.reduce((sum, f) => sum + (Number.isFinite(f?.chars) ? f.chars : 0), 0);
  const overflow = model === 'auto' && cloud.length > 0 && size > 8000;
  // A single keystroke can cross the local limit while a file is attached.
  // Show the proposed destination before the user opens the review.
  const autoCloud = model === 'auto' && (!local.length || overflow) ? cloud.find(cloudProvider) : null;
  const label = autoCloud ? 'Auto · ' + display(autoCloud) : display(model);
  if ($('modelname').textContent !== label) {
    $('modelname').textContent = label;
    $('models').title = 'Choose a model · ' + label;
    $('models').setAttribute('aria-label', 'Select model · ' + label);
  }
  const footer = $('extras');
  let html = '';
  const imageBlocked = draftImage && (draftImage.missing || !canAttachImage());
  if (imageBlocked || gone || (hold && !overflow)) $('send').disabled = true;
  // Never send while the screen shows another chat, or while an earlier send is unconfirmed.
  const unsure = ops.get(chat);
  // An existing chat is sent against its latest displayed turn. Without one, wait for a reload.
  if (!transcriptReady() || unsure || (chat && !lastTurnId())) $('send').disabled = true;
  // Recovery, Check status and Stop are independent; none may hide another.
  const groups = [];
  if (typeof pendingSelections !== 'undefined' && pendingSelections.length) {
    const count = pendingSelections.length;
    const waiting = count === 1 ? 'Desktop selection waiting' : count + ' desktop selections waiting';
    groups.push('<small role="status">' + (selectionNotice || waiting) + '</small>' +
      btn('selection-review','',icon('file') + 'Review selection','chip') +
      btn('selection-discard','',icon('trash') + 'Discard selection','chip'));
  }
  if (orphan) {
    const more = orphanQueue.length - 1;
    groups.push('<small>Unsent draft from a deleted chat' + (more > 0 ? ' · ' + more + ' more waiting' : '') + '.</small>' +
      btn('orphan-copy','',icon('copy') + 'Copy','chip') +
      btn('orphan-move','',icon('plus') + 'Move to new chat','chip') +
      btn('orphan-discard','',icon('trash') + 'Discard','chip'));
  }
  if (unsure && !locked) {
    groups.push('<small role="status">Your message may have been sent. Check before sending again.</small>' +
      btn('check-status','',icon('refresh') + 'Check status','border'));
  }
  if (task) {
    let controls = btn('trace',task.id,icon('pulse') + 'View activity','chip');
    if (task.status === 'approval') controls += btn('review',task.id,'Review request','border');
    else if (task.status !== 'stopping') controls += btn('stop',task.id,icon('stop') + 'Stop generating','chip');
    groups.push(controls);
  }
  if ((unsure && !locked) || task) {
    // Status controls already explain why Send is off.
  } else if (draftImage?.missing && canAttachImage()) {
    html = '<small>Reattach the image or remove it to send just the text.</small>' + btn('pick-image','','Reattach image','border');
  } else if (imageBlocked) {
    html = '<small>Choose a local vision model or a CLI for this image.</small>' + btn('models','','Choose model','border');
  } else if (gone) {
    html = '<small class="missing">' + (gone === 1 ? 'An attached file was' : gone + ' attached files were') +
      ' deleted. Remove ' + (gone === 1 ? 'it' : 'them') + ' to send.</small>';
  } else if (missing) {
    html = '<small>Selected model unavailable.</small>' + btn('models','','Choose another model','border');
  } else if (hold && !overflow) {
    html = '<small>' + e(plan.paused ? 'Waiting for the device to cool.' : 'Low available memory.') +
      (model === 'auto' && cloud.length ? ' Auto uses cloud only above 8,000 characters.' : '') +
      '</small>' + btn('tab','settings','Check limits','chip') + btn('models','','Change model','chip');
  } else if (noRoute) {
    html = btn('tab','library',icon('library')+'Set up a model','primary chip') +
      btn('use','search',icon('search')+'Search a file','chip') +
      (state.inventory.cloud.length ? btn('tab','settings',icon('cloud')+'Cloud settings','chip') : '') +
      btn('open-agent','',icon('folder')+'File actions','chip') + btn('skill-add','',icon('plus')+'Install a skill','chip');
  } else if (needs) {
    html = btn('harnesses','',icon('harness') + 'Change skill','chip');
  } else if (noModel || model === 'search') {
    html = '<small>File search finds matching text on this device.</small>';
  } else if (draftImage) {
    html = '<small>This image is for this message only. It will not be saved in chat.</small>';
  } else if (harness === 'direct' && (attached.length || $('prompt').value.trim())) {
    html = contextActions();
  } else if (!chat && harness === 'direct') {
    html = btn('open-agent','',icon('folder')+'File actions','chip') +
      btn('skill-add','',icon('plus')+'Install a skill','chip') +
      btn('quick-actions','',icon('magic')+'Quick actions','chip');
  } else if (!orphan) {
    html = '<small>Enter to send · Shift + Enter for a new line</small>';
  }
  if (html) groups.push(html);
  html = groups.length > 1
    ? groups.map((group) => '<div class="extras-group">' + group + '</div>').join('')
    : groups.join('');
  if (html !== lastFooter) {
    footer.innerHTML = html;
    lastFooter = html;
  }
}

function sourceFiles(turn) {
  return (turn.events || []).filter((event) => event.action === 'read')
    .map((event) => state.files.find((file) => file.id === event.asset)).filter(Boolean);
}

// Only Direct local chat includes the preceding answer. Never attach old
// files or hand a continuation to Auto, a cloud provider or File search.
function canContinue(turn) {
  return turn === turns[turns.length - 1] && turn.status === 'done' && turn.answer &&
    state.inventory.models.some(item => item.name === turn.model);
}

function transcript() {
  if (!transcriptReady()) return '<div class="thread"><p class="dim" id="opening">Loading this chat…</p></div>';
  const rows = turns.map((turn) => {
    const pending = active(turn);
    const mode = harnesses().find((item) => item.id === turn.harness);
    const files = sourceFiles(turn).map((f) =>
      btn('file',f.id,icon('file') + '<span class="cut">' + e(f.name) + '</span>', 'chip')).join('');
    const content = turn.status === 'approval'
      ? `<div class="notice">${e(turn.reason)}<div class="buttons">${btn('review', turn.id, 'Review request', 'primary')}${btn('stop', turn.id, 'Decline', 'border')}</div></div>`
      : turn.answer
        ? `<div class="answer" id="response-${e(turn.id)}">${e(turn.answer)}</div>` +
          (['stopped', 'failed'].includes(turn.status)
            ? `<p class="notice">Incomplete response. ${e(turn.reason || '')}</p>` : '')
        : pending
          ? `<div class="waiting" id="response-${e(turn.id)}"><span class="dot"></span><span role="status" id="waiting-${e(turn.id)}">${e(waitLabel(turn))}</span></div>`
          : `<p>${e(turn.status === 'interrupted' ? 'Interrupted at restart.' : turn.reason)}</p>`;
    return `<article class="turn" id="turn-${e(turn.id)}"><div class="user">${e(turn.question)}</div>
      ${files ? '<div class="buttons sources">' + files + '</div>' : ''}
      <div class="by"><img width="22" height="22" src="/icon.svg" alt="">${e(display(turn.model))}
        ${mode && mode.id !== 'direct' && !['offline','search'].includes(turn.model) ? '<small>· ' + e(mode.name) + '</small>' : ''}
        ${turn.status !== 'done' ? status(turn) : ''}</div>
      ${content}
      <div class="buttons reply-actions">
        ${canSwitch(turn) ? btn('switch-model',turn.id,icon('layers')+'Try another model','recovery') : ''}
        ${canContinue(turn) ? btn('continue',turn.id,icon('play')+'Continue','fine','Draft a local follow-up in Direct') : ''}
        ${turn.answer && !pending ? btn('copy',turn.id,icon('copy')+'Copy','fine') : ''}
        ${turn.answer && !pending && files ? btn('check-sources',turn.id,icon('compare')+'Check sources','fine') : ''}
        ${turn.answer && !pending ? btn('save-answer',turn.id,icon('save')+'Save as file','fine') : ''}
        ${!pending ? btn('reuse',turn.id,icon('edit')+'Edit prompt','fine') : ''}
        ${btn('trace', turn.id, icon('pulse')+'View activity','fine')}
      </div></article>`;
  }).join('');
  return `<div class="thread">${rows}</div>`;
}
// A provider failure is never permission to try a different account.
// Bind the picker to this chat and prepare an editable draft only on selection.
let recoveryPicker;
const chatModels = () => [
  ...state.inventory.models.map(m => m.name),
  ...(state.prefs.cloud === 'ask' ? state.inventory.cloud.filter(cloudProvider) : []),
];
const hadImage = turn => turn.events?.some(event => event.action === 'image');
const alternatives = turn => (hadImage(turn) ? availableImageModels() : chatModels()).filter(id => id !== turn.model);
const canSwitch = turn => ['failed','interrupted'].includes(turn.status) &&
  !turns.some(active) && alternatives(turn).length > 0;
function switchModel(id) {
  const turn = turns.find(item => item.id === id);
  if (!turn || !canSwitch(turn) || !transcriptReady() || ops.has(chat) || importing || view !== 'chat') return;
  const options = alternatives(turn);
  const image = hadImage(turn);
  const rows = options.map(name => {
    const cli = cliProviders.includes(name);
    const detail = cli ? 'CLI sign-in · Review before sending' :
      cloudProvider(name) ? 'Separate API billing · Review before sending' : 'On this device';
    return btn('recover-with', name, icon(cli ? 'code' : cloudProvider(name) ? 'cloud' : 'layers') +
      '<div class="wrap"><strong>' + e(display(name)) + '</strong><small>' + detail + '</small></div>' +
      icon('chevron'), 'row');
  });
  modal('Try another model', '<p>Choose where to retry. You can edit your message before sending.</p>' +
    (image ? '<p class="notice">Attach the original image again. AI OS did not save it.</p>' : '') +
    '<div class="choices">' + rows.join('') + '</div>');
  recoveryPicker = {dialogVersion, chat, id, options};
}

function recoverWith(name) {
  const picker = recoveryPicker;
  if (!picker || picker.dialogVersion !== dialogVersion || !$('modal').open) return;
  recoveryPicker = null;
  close();
  const turn = turns.find(item => item.id === picker.id);
  if (view !== 'chat' || picker.chat !== chat || !transcriptReady() || ops.has(chat) || importing ||
      !turn || !canSwitch(turn) || !picker.options.includes(name) || !alternatives(turn).includes(name)) {
    return toast('The chat or model list changed. Choose a model again.');
  }
  return replyAction('recover', picker.id, name);
}

async function replyAction(action, id, targetModel) {
  const turn = turns.find((item) => item.id === id);
  if (!turn) return;
  if (action === 'copy') {
    try {
      await navigator.clipboard.writeText(turn.answer);
      toast('Answer copied.');
    } catch {
      modal('Copy answer','<textarea id="copy-answer" readonly rows="7">' + e(turn.answer) + '</textarea>');
      $('copy-answer').select();
    }
    return;
  }
  if (importing || ops.has(chat) || !transcriptReady()) return toast('Finish the pending request before changing this draft.');
  if (($('prompt').value.trim() || attached.length || draftImage) && !confirm('Replace the current draft and its attachments?')) return;
  if (action === 'continue') {
    if (!canContinue(turn) || !transcriptReady() || importing || ops.has(chat)) return;
    model = turn.model;
    harness = 'direct';
    attached = [];
    draftImage = null;
    $('prompt').value = 'Continue';
    compose();
    saveDraft();
    fitPrompt();
    $('prompt').focus();
    return;
  }
  draftImage = hadImage(turn) ? {name: 'Original image', missing: true} : null;
  $('prompt').value = turn.question;
  // Keep every original source, including deleted ones, so Send stays disabled
  // until the user deliberately removes them.
  const reads = (turn.events || []).filter((event) => event.action === 'read' && event.asset);
  attached = [...new Set(reads.map((event) => event.asset))].slice(0, 4);
  for (const event of reads) {
    const name = /^Read (.+) locally$/.exec(event.label || '')?.[1];
    if (name && !attachedNames.has(event.asset)) attachedNames.set(event.asset, name);
  }
  harness = turn.harness || 'direct';
  if (action === 'recover') model = targetModel;
  else if (turn.model === 'search') model = 'search';
  else if (model === 'search') model = 'auto';
  compose();
  saveDraft();
  fitPrompt();
  $('prompt').focus();
  if (attached.some((id) => !state.files.some((f) => f.id === id)))
    toast('Some original files were deleted. Remove them to send.');
}

async function importDrop(files) {
  if (files.some(file => file.type.startsWith('image/'))) {
    if (files.length !== 1) throw Error('Drop one image at a time, separately from text files.');
    if (draftImage && !draftImage.missing && !confirm('Replace the image in this draft?')) return;
    await attachImage(files[0], true);
    return;
  }
  if (files.some(file => file.type === 'application/pdf' || /\.pdf$/i.test(file.name)))
    throw Error(typeof nativeAttachmentChoice === 'function' && nativeAttachmentChoice()
      ? 'Use the paperclip and choose Read PDF or image text to review this PDF on your Mac.'
      : 'Use the personal Mac app to read PDFs, or attach a text file.');
  return upload(files, true);
}

function initWorkspace() {
  $('quick-key').textContent = platformKey + ' K';
  const [initialView, id] = locationView();
  view = initialView;
  chat = id || '';
  restoreDraft(chat);
  window.addEventListener('hashchange', () => {
    if (selectionId()) return receiveSelection();
    if (locked) return writeLocation(true);
    const [next, target] = locationView();
    go(next, target, true).catch(fail);
  });
  document.addEventListener('input', (ev) => {
    if (ev.target.id === 'query') quickResults(ev.target.value);
    if (ev.target.id === 'history-search') drawHistory();
  });
  document.addEventListener('keydown', (ev) => {
    if (ev.isComposing) return;
    if (ev.target.id === 'query') moveResult(ev);
    if ((ev.metaKey || ev.ctrlKey) && ev.key.toLowerCase() === 'k' && state) {
      ev.preventDefault();
      // The old input can outlive a closed dialog until its close event runs.
      if ($('modal').open) $('query')?.select();
      else if (!locked) quickSearch();
    }
  });
  document.addEventListener('submit', (ev) => {
    if (ev.target.id !== 'chat-title') return;
    ev.preventDefault();
    updateChat(ev.target.dataset.id, {title: $('rename').value.trim()}).catch(fail);
  });

  const acceptDrop = () => state && view === 'chat' && !$('modal').open && !locked && !importing && $('history').hidden;
  $('prompt').addEventListener('paste', ev => {
    const files = Array.from(ev.clipboardData?.files || []);
    if (!files.some(file => file.type.startsWith('image/'))) return;
    // Text copied from a web page can include an incidental image.
    if (ev.clipboardData.getData('text/plain')) return;
    ev.preventDefault();
    if (acceptDrop()) importDrop(files).catch(fail);
  });
  const clear = () => $('drop').hidden = true;
  document.addEventListener('dragover', (ev) => {
    if (!ev.dataTransfer.types.includes('Files')) return;
    ev.preventDefault();
    const allowed = acceptDrop();
    $('drop').hidden = !allowed;
    ev.dataTransfer.dropEffect = allowed ? 'copy' : 'none';
  });
  document.addEventListener('dragleave', (ev) => { if (!ev.relatedTarget) clear(); });
  document.addEventListener('dragend', clear);
  window.addEventListener('blur', clear);
  document.addEventListener('drop', (ev) => {
    clear();
    if (!ev.dataTransfer.types.includes('Files')) return;
    ev.preventDefault();
    if (acceptDrop()) importDrop(Array.from(ev.dataTransfer.files)).catch(fail);
  });
}


function modelInfo(m) {
  const fit = state.compute?.fits[m.name];
  const pieces = [fmt(m.size) + ' file', localVision(m) ? 'Vision' : null, m.quant, fit?.moe ? 'Native MoE' : null,
    m.resident ? fmt(m.resident) + ' loaded' : m.loaded ? 'Loaded' : null];
  if (fit?.blocked) pieces.push(fit.blocked);
  else if (m.name === state.compute?.recommended) pieces.push('Auto choice');
  return pieces.filter(Boolean).join(' · ');
}
function localPerformance() {
  const plan = state.compute;
  if (!plan) return '';
  const hw = plan.hardware, opt = plan.options;
  const displayMode = {auto: 'Automatic', eco: 'Economy', experts: 'Prefer experts'};
  const heat = {unknown:'Unavailable', nominal:'Normal', fair:'Warm', serious:'High', critical:'Critical'};
  const ram = n => +(n / 1073741824).toFixed(1) + ' GiB';
  const memory = hw.ram_available == null ? 'Unavailable' : ram(hw.ram_available);
  const percent = hw.ram_total && hw.ram_available != null ?
    Math.max(0, Math.min(100, Math.round(100 - 100 * hw.ram_available / hw.ram_total))) : null;
  const preferred = plan.recommended || (state.inventory.models.length ? 'No model fits' : 'None installed');
  const row = (name, value, info) =>
    `<div class="row"><div><strong>${e(name)}</strong><small>${e(info)}</small></div><span class="metric">${e(value)}</span></div>`;
  return section('Local performance') +
    `<div class="panel performance">
      <label class="row"><div><strong>Local inference</strong><small>Automatic adapts to memory and heat. Economy limits work. Prefer experts favors a native MoE model that fits.</small></div>
      <select id="compute" aria-label="Local inference">${Object.entries(displayMode).map(([v,label]) =>
        `<option value="${v}" ${v === plan.mode ? 'selected' : ''}>${label}</option>`).join('')}</select></label>
      <div class="resource-grid">
        <div><small>Available memory</small><strong>${memory}</strong>
          ${percent === null ? '<small>Estimate unavailable</small>' :
            `<progress aria-label="Estimated used memory" value="${percent}" max="100"></progress><small>of ${ram(hw.ram_total)} total · estimate</small>`}</div>
        <div><small>Thermal pressure</small><strong>${heat[hw.thermal] || 'Unavailable'}${hw.temp_c == null ? '' : ' · ' + hw.temp_c.toFixed(1) + ' °C'}</strong>
          <small>${e(hw.source)}</small></div>
      </div>
      ${row('Auto selection',preferred,'Manual model selection stays fixed.')}
      ${row('Next Auto request', plan.paused ? 'On hold' : opt.num_thread + (opt.num_thread === 1 ? ' CPU thread' : ' CPU threads'),plan.note)}
      ${row('Context window', opt.num_ctx.toLocaleString() + ' tokens', 'Up to ' + opt.num_predict + ' new tokens · batch ' + opt.num_batch + ' · keep loaded for ' + plan.keep_alive)}
    </div>
    <details class="resource-help"><summary>How do experts and heat limits work?</summary>
      <p>Mixture of experts (MoE) models select a subset of their trained experts for each token. They still need room for all their weights. Open View activity after an answer to see the routing configuration when Ollama reports it.</p>
      <p>High thermal pressure pauses new generations. The operating system places threads on cores. CPU thread requests do not cap GPU usage. File search remains available while cooling.</p></details>`;
}
