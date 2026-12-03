const REVIEW_REFRESH_MS = 2000;
const SHORT_SHA_LENGTH = 7;

const SEVERITY_PILLS = {
  high: { label: 'High', variant: 'danger' },
  medium: { label: 'Medium', variant: 'warning' },
  low: { label: 'Low', variant: 'low' },
};

const STATUS_PILLS = {
  queued: () => pill('Queued', 'neutral'),
  running: () => pill('Running', 'info', icon('spinner', { size: 12, strokeWidth: 3, spin: true })),
  posted: () => pill('Posted', 'success', icon('check', { size: 12, strokeWidth: 3 })),
  failed: () => pill('Failed', 'danger', icon('cross', { size: 12, strokeWidth: 3 })),
};

const root = document.getElementById('review');
const reviewId = new URLSearchParams(location.search).get('id');

let review = null;
let selectedFilename = null;

document.getElementById('back-link').prepend(icon('back'));

function lineRange(comment) {
  if (comment.line === comment.end_line) {
    return `line ${comment.line}`;
  }
  return `lines ${comment.line}–${comment.end_line}`;
}

function countLabel(count, singular, plural) {
  return count === 1 ? `1 ${singular}` : `${count} ${plural}`;
}

function renderHeader() {
  const fileCount = review.files.length;
  const labels = [el('span', {}, review.repository), STATUS_PILLS[review.status]()];
  if (review.is_draft) {
    labels.push(pill('Draft', 'neutral'));
  }
  const meta = [`by ${review.author} · commit `, el('code', { className: 'sha' }, review.head_sha.slice(0, SHORT_SHA_LENGTH))];
  if (fileCount > 0) {
    meta.push(` · ${countLabel(fileCount, 'file', 'files')} changed`);
  }

  return el('header', { className: 'detail-header' },
    el('div', { className: 'detail-header-text' },
      el('div', { className: 'detail-header-labels' }, labels),
      el('h1', {}, `#${review.pr_number} ${review.title}`),
      el('p', {}, meta)),
    el('a', { href: review.html_url, className: 'btn' }, 'Open on GitHub', icon('external', { size: 14 })));
}

function renderSummary() {
  if (review.status === 'queued' || review.status === 'running') {
    return el('section', { className: 'panel' },
      el('h2', { style: 'margin: 0; font-size: 18px' }, 'Summary'),
      el('p', { className: 'empty-text' }, 'This review has not finished yet. The page updates when it is done.'));
  }
  if (review.status === 'failed') {
    return el('section', { className: 'panel' },
      el('h2', { style: 'margin: 0; font-size: 18px' }, 'The review failed'),
      el('p', { className: 'page-error' }, review.error),
      el('button', { type: 'button', className: 'btn', style: 'align-self: flex-start', onClick: retry }, icon('refresh'), 'Retry'));
  }

  const comments = review.files.flatMap((file) => file.comments);
  const severityPills = Object.entries(SEVERITY_PILLS)
    .map(([severity, { label, variant }]) => {
      const count = comments.filter((comment) => comment.severity === severity).length;
      return count === 0 ? null : pill(`${count} ${label.toLowerCase()}`, variant);
    });
  const durationMs = Date.parse(review.finished_at) - Date.parse(review.started_at);

  return el('section', { className: 'panel' },
    el('h2', { style: 'margin: 0; font-size: 18px' }, 'Summary'),
    el('p', { className: 'summary-text' }, review.summary),
    el('dl', { className: 'facts' },
      el('div', {}, el('dt', { className: 'label' }, 'Comments'),
        el('dd', { className: 'severity-counts' }, comments.length === 0 ? 'None' : severityPills)),
      el('div', {}, el('dt', { className: 'label' }, 'Posted'), el('dd', {}, `${review.posted_comment_count} of ${review.comment_count}`)),
      el('div', {}, el('dt', { className: 'label' }, 'Reviewed'), el('dd', {}, formatTime(review.finished_at))),
      el('div', {}, el('dt', { className: 'label' }, 'Duration'), el('dd', {}, formatDuration(durationMs))),
      el('div', {}, el('dt', { className: 'label' }, 'Model'), el('dd', {}, review.model)),
      el('div', {}, el('dt', { className: 'label' }, 'Tokens'), el('dd', {}, review.tokens.toLocaleString()))));
}

function renderFileList() {
  const buttons = review.files.map((file) => {
    const selected = file.filename === selectedFilename;
    const skipped = file.status === 'skipped';
    const badge = skipped
      ? el('span', { style: 'font-size: 12px; font-weight: 600' }, 'Skipped')
      : pill(String(file.comments.length), selected ? 'info' : 'neutral');
    return el('button', {
      type: 'button',
      className: skipped ? 'file-btn skipped' : 'file-btn',
      'aria-current': selected ? 'true' : 'false',
      onClick: () => {
        selectedFilename = file.filename;
        render();
      },
    }, el('span', { className: 'file-name', title: file.filename }, file.filename), badge);
  });

  const skipNotes = review.files
    .filter((file) => file.status === 'skipped')
    .map((file) => el('p', { className: 'skip-note' }, `${file.filename}: ${file.skip_reason}`));

  return el('nav', { className: 'panel file-nav', 'aria-label': 'Changed files' },
    el('span', { className: 'label' }, 'Files'), buttons, skipNotes);
}

function renderCodeChange(comment) {
  if (!comment.replacement_code) return null;
  const prefixLines = (code, prefix) => code.split('\n').map((line) => `${prefix} ${line}`).join('\n');
  return el('div', { className: 'code-change' },
    comment.original_code ? el('pre', { className: 'code-block code-removed' }, prefixLines(comment.original_code, '-')) : null,
    el('pre', { className: 'code-block code-added' }, prefixLines(comment.replacement_code, '+')));
}

function renderComment(comment) {
  const severity = SEVERITY_PILLS[comment.severity];
  const metaEnd = comment.posted
    ? el('a', { href: review.github_review_url, className: 'push-right' }, 'View on GitHub')
    : el('span', { className: 'push-right' }, pill('Not posted', 'neutral'));

  return el('article', { className: comment.posted ? 'comment-card' : 'comment-card not-posted' },
    el('div', { className: 'comment-body' },
      el('div', { className: 'comment-meta' },
        pill(severity.label, severity.variant),
        el('span', {}, `${comment.category} · ${lineRange(comment)}`),
        metaEnd),
      el('h3', {}, comment.title),
      el('p', {}, comment.suggestion),
      comment.posted ? null : el('p', { className: 'not-posted-reason' }, icon('infoCircle'), comment.not_posted_reason)),
    renderCodeChange(comment));
}

function renderSelectedFile() {
  const file = review.files.find((candidate) => candidate.filename === selectedFilename);
  const heading = el('div', { className: 'file-comments-heading' }, el('h2', { id: 'file-heading' }, file.filename));
  const content = [];

  if (file.status === 'skipped') {
    heading.append(el('span', {}, 'Skipped'));
    content.push(el('p', { className: 'empty-text' }, file.skip_reason));
  } else {
    const postedCount = file.comments.filter((comment) => comment.posted).length;
    heading.append(el('span', {}, `${countLabel(file.comments.length, 'comment', 'comments')} · ${postedCount} posted`));
    if (file.summary) {
      content.push(el('p', { className: 'empty-text' }, file.summary));
    }
    if (file.comments.length === 0) {
      content.push(el('p', { className: 'empty-text' }, 'No comments for this file.'));
    }
    content.push(...file.comments.map(renderComment));
  }

  return el('section', { className: 'file-comments', 'aria-labelledby': 'file-heading' }, heading, content);
}

function render() {
  document.title = `#${review.pr_number} ${review.title} · Git Code Review`;
  const parts = [renderHeader(), renderSummary()];
  if (review.files.length > 0) {
    parts.push(el('div', { className: 'detail-columns' }, renderFileList(), renderSelectedFile()));
  }
  root.replaceChildren(...parts);
}

function pickFirstFile() {
  const withComments = review.files.find((file) => file.comments.length > 0);
  const firstReviewed = review.files.find((file) => file.status === 'reviewed');
  const first = withComments ?? firstReviewed ?? review.files[0];
  if (first !== undefined) {
    selectedFilename = first.filename;
  }
}

async function retry() {
  try {
    await api('POST', `/api/reviews/${review.id}/retry`);
    await load();
  } catch (error) {
    root.prepend(el('p', { className: 'page-error', role: 'alert' }, error.message));
  }
}

async function load() {
  if (!reviewId) {
    root.replaceChildren(el('p', { className: 'page-error' }, 'The address has no review id.'));
    return;
  }
  try {
    review = await api('GET', `/api/reviews/${encodeURIComponent(reviewId)}`);
  } catch (error) {
    root.replaceChildren(el('p', { className: 'page-error', role: 'alert' }, error.message));
    return;
  }
  if (selectedFilename === null) {
    pickFirstFile();
  }
  render();
  if (review.status === 'queued' || review.status === 'running') {
    setTimeout(load, REVIEW_REFRESH_MS);
  }
}

load();
