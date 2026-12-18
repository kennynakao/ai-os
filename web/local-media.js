'use strict';

function nativeAttachmentChoice() {
  if (!globalThis.webkit?.messageHandlers?.aiOSMedia || attached.length >= 4) return '';
  return btn('read-media', '', icon('file') + 'Read PDF or image text', 'border') +
    '<p>Extract text on this Mac, including scanned pages. Review it before saving.</p>';
}

async function mediaAction(action) {
  if (action === 'save-media') {
    const preview = $('media-text');
    if (!preview?.item || !$('modal').open) return;
    if (preview.ticket !== navigation || preview.sources !== attached || importing || attached.length >= 4) {
      close();
      return toast('Draft changed. Choose the file again.');
    }
    const {name, content} = preview.item;
    close();
    preview.remove();
    return upload([new File([content], name, {type:'text/plain'})], true);
  }
  if (!nativeAttachmentChoice() || importing) return;
  const ticket = navigation, sources = attached;
  modal('Read PDF or image', '<p id="media-wait" role="status">Choose a file. Text extraction runs on this Mac and may take a moment.</p>');
  const wait = $('media-wait');
  try {
    const item = await globalThis.webkit.messageHandlers.aiOSMedia.postMessage('choose');
    if (!$('modal').open || wait !== $('media-wait')) return;
    if (!item) return close();
    if (ticket !== navigation || sources !== attached || view !== 'chat') {
      close();
      return toast('Draft changed. Choose the file again.');
    }
    modal('Review extracted text', '<div class="skill-screen"><strong>' + e(item.name) +
      '</strong><pre class="local-preview" id="media-text" tabindex="0"></pre>' +
      '<small>Check names and numbers for reading errors. Only the text is saved to your workspace. Import workflows may run.</small>' +
      '<div class="buttons">' + btn('save-media', '', 'Save &amp; attach text', 'primary') +
      btn('close', '', 'Cancel', 'border') + '</div></div>');
    const preview = $('media-text');
    preview.textContent = item.content;
    Object.assign(preview, {ticket, sources, item});
  } catch (err) {
    if ($('modal').open && wait === $('media-wait')) wait.textContent = err.message || 'Could not read the file.';
  }
}
$('modal').addEventListener('close', () => {
  if (!$('modal').open) $('media-text')?.remove();
});
