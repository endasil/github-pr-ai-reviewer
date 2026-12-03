const STATUS_REFRESH_MS = 2000;
const NEW_ROW_HIGHLIGHT_MS = 10000;
const REPOSITORY_COLUMN_COUNT = 5;
const RECENT_COLUMN_COUNT = 6;
const FORM_HINT = 'Example: endasil/game-server or https://github.com/endasil/game-server';

const form = document.getElementById('add-repository-form');
const input = document.getElementById('repository-input');
const addButton = document.getElementById('add-repository-button');
const formMessage = document.getElementById('add-repository-message');
const pageError = document.getElementById('page-error');

let highlightedRepositoryId = null;

function showPageError(message) {
  pageError.hidden = message === null;
  pageError.textContent = message ?? '';
}

function setFormState(state, message) {
  const checking = state === 'checking';
  input.disabled = checking;
  addButton.disabled = checking;
  if (checking) {
    addButton.replaceChildren(icon('spinner', { strokeWidth: 2.5, spin: true }), 'Checking…');
  } else {
    addButton.replaceChildren(icon('plus'), 'Add');
  }

  const isError = state === 'error';
  input.classList.toggle('input-error', isError);
  input.setAttribute('aria-invalid', isError ? 'true' : 'false');

  formMessage.className = `form-message form-message-${state}`;
  const messageIcons = { error: icon('alertCircle'), added: icon('checkCircle') };
  formMessage.replaceChildren(messageIcons[state] ?? '', message);
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const text = input.value.trim();
  setFormState('checking', `Asking GitHub for ${text}…`);
  try {
    const repository = await api('POST', '/api/repositories', { repository: text });
    input.value = '';
    highlightedRepositoryId = repository.id;
    setTimeout(() => {
      highlightedRepositoryId = null;
    }, NEW_ROW_HIGHLIGHT_MS);
    setFormState('added', `Added ${repository.full_name}. The first poll runs now.`);
    await refreshStatus();
  } catch (error) {
    setFormState('error', error.message);
    input.focus();
  }
});

async function runAction(action) {
  try {
    await action();
    await refreshStatus();
  } catch (error) {
    showPageError(error.message);
  }
}

function repositoryStatusPill(repository) {
  const smallIconOptions = { size: 12, strokeWidth: 3 };
  if (repository.paused) {
    return pill('Paused', 'neutral', icon('pause', smallIconOptions));
  }
  if (repository.reviewing_pr_number !== null) {
    return pill(`Reviewing #${repository.reviewing_pr_number}`, 'info', icon('spinner', { ...smallIconOptions, spin: true }));
  }
  if (repository.polling || repository.last_polled_at === null) {
    return pill('Polling…', 'info', icon('spinner', { ...smallIconOptions, spin: true }));
  }
  if (repository.last_error) {
    return pill('Error', 'danger', icon('exclamation', smallIconOptions));
  }
  return pill('Idle', 'success', el('span', { className: 'dot' }));
}

function repositoryActions(repository) {
  const pauseButton = repository.paused
    ? el('button', {
      type: 'button',
      className: 'btn icon-btn',
      'aria-label': `Resume polling of ${repository.full_name}`,
      'data-focus-key': `pause-${repository.id}`,
      onClick: () => runAction(() => api('POST', `/api/repositories/${repository.id}/resume`)),
    }, icon('play'))
    : el('button', {
      type: 'button',
      className: 'btn icon-btn',
      'aria-label': `Pause polling of ${repository.full_name}`,
      'data-focus-key': `pause-${repository.id}`,
      onClick: () => runAction(() => api('POST', `/api/repositories/${repository.id}/pause`)),
    }, icon('pause'));

  return el('div', { className: 'actions' },
    el('button', {
      type: 'button',
      className: 'btn',
      'data-focus-key': `poll-${repository.id}`,
      onClick: () => runAction(() => api('POST', `/api/repositories/${repository.id}/poll`)),
    }, icon('refresh'), 'Poll now'),
    pauseButton,
    el('button', {
      type: 'button',
      className: 'btn icon-btn',
      'aria-label': `Remove ${repository.full_name}`,
      'data-focus-key': `remove-${repository.id}`,
      onClick: () => {
        if (confirm(`Remove ${repository.full_name}? Its review history is deleted too.`)) {
          runAction(() => api('DELETE', `/api/repositories/${repository.id}`));
        }
      },
    }, icon('trash')));
}

function renderRepositories(repositories) {
  const countText = repositories.length === 1 ? '1 repository' : `${repositories.length} repositories`;
  document.getElementById('repository-count').textContent = countText;

  const rows = [];
  if (repositories.length === 0) {
    rows.push(el('tr', {}, el('td', { colspan: REPOSITORY_COLUMN_COUNT, className: 'muted' }, 'Add a repository to start.')));
  }
  for (const repository of repositories) {
    const showError = Boolean(repository.last_error) && !repository.paused;
    const classNames = [];
    if (showError) {
      classNames.push('has-error-row');
    }
    if (repository.id === highlightedRepositoryId) {
      classNames.push('highlight');
    }
    rows.push(el('tr', { className: classNames.join(' ') },
      el('td', {}, el('a', { href: repository.html_url, className: 'repo-link' }, repository.full_name)),
      el('td', {}, repositoryStatusPill(repository)),
      el('td', { className: 'muted' }, formatAgo(repository.last_polled_at)),
      el('td', {}, repository.open_pr_count === null ? '–' : String(repository.open_pr_count)),
      el('td', {}, repositoryActions(repository))));
    if (showError) {
      rows.push(el('tr', {}, el('td', { colspan: REPOSITORY_COLUMN_COUNT, className: 'row-error' }, repository.last_error)));
    }
  }
  document.getElementById('repository-rows').replaceChildren(...rows);
}

const REVIEW_STEPS = ['diff', 'files', 'post'];

function stepLabel(step, review) {
  if (step === 'diff') return 'Get diff';
  if (step === 'post') return 'Post review';
  if (review.files_total === 0) return 'Review files';
  return `Review files ${review.files_done} of ${review.files_total}`;
}

function progressPercent(review) {
  if (review.step === 'post') return 100;
  if (review.step === 'diff' || review.files_total === 0) return 0;
  return (review.files_done / review.files_total) * 100;
}

function progressDescription(review) {
  if (review.step === 'diff') return ['Getting the list of changed files'];
  if (review.step === 'post') return ['Posting the review on GitHub'];
  if (review.current_file === null) return ['Writing the summary'];
  return ['Reviewing ', el('code', {}, review.current_file)];
}

function renderCurrentReview(review) {
  const container = document.getElementById('current-review');
  if (review === null) {
    container.replaceChildren(el('p', { className: 'empty-text' }, 'No review is running.'));
    return;
  }

  const activeIndex = REVIEW_STEPS.indexOf(review.step);
  const steps = REVIEW_STEPS.map((step, index) => {
    if (index < activeIndex) {
      return el('li', { className: 'step-done' }, icon('checkCircle', { size: 18 }), stepLabel(step, review));
    }
    if (index === activeIndex) {
      return el('li', { className: 'step-active' }, icon('spinner', { size: 18, strokeWidth: 2.5, spin: true }), stepLabel(step, review));
    }
    return el('li', {}, icon('circle', { size: 18 }), stepLabel(step, review));
  });

  const percent = progressPercent(review);
  const draftLabel = review.is_draft ? ' · draft' : '';
  container.replaceChildren(el('div', { className: 'review-card' },
    el('div', { className: 'review-card-title' },
      el('a', { href: review.html_url }, `${review.repository} #${review.pr_number}`),
      el('span', { style: 'font-weight: 600' }, review.title),
      el('span', { className: 'review-meta' }, `by ${review.author}${draftLabel} · commit `, el('code', { className: 'sha' }, review.head_sha.slice(0, 7)))),
    el('ol', { className: 'steps' }, steps),
    el('div', {
      className: 'progress-track',
      role: 'progressbar',
      'aria-label': 'Review progress',
      'aria-valuemin': '0',
      'aria-valuemax': '100',
      'aria-valuenow': String(Math.round(percent)),
    }, el('div', { className: 'progress-fill', style: `width: ${percent}%` })),
    el('div', { className: 'progress-text' },
      el('span', {}, ...progressDescription(review)),
      el('span', {}, formatDuration(Date.now() - Date.parse(review.started_at))))));
}

function renderQueue(queue) {
  const items = queue.map((review) => el('a', { href: review.html_url }, `${review.repository} #${review.pr_number} · ${review.title}`));
  if (items.length === 0) {
    items.push(el('span', { className: 'empty-text' }, 'The queue is empty.'));
  }
  document.getElementById('queue-items').replaceChildren(...items);
}

function renderRecentReviews(reviews) {
  const rows = [];
  if (reviews.length === 0) {
    rows.push(el('tr', {}, el('td', { colspan: RECENT_COLUMN_COUNT, className: 'muted' }, 'No reviews yet.')));
  }
  for (const review of reviews) {
    const failed = review.status === 'failed';
    const result = failed
      ? pill('Failed', 'danger', icon('cross', { size: 12, strokeWidth: 3 }))
      : pill('Posted', 'success', icon('check', { size: 12, strokeWidth: 3 }));
    const githubCell = failed
      ? el('button', {
        type: 'button',
        className: 'btn',
        'data-focus-key': `retry-${review.id}`,
        onClick: () => runAction(() => api('POST', `/api/reviews/${review.id}/retry`)),
      }, icon('refresh'), 'Retry')
      : el('a', { href: review.github_review_url, style: 'display: inline-flex; align-items: center; gap: 4px' }, 'Open', icon('external', { size: 14 }));

    rows.push(el('tr', { className: failed ? 'has-error-row' : '' },
      el('td', {}, el('a', { href: `review.html?id=${review.id}`, className: 'repo-link' }, `#${review.pr_number} ${review.title}`)),
      el('td', { className: 'muted' }, review.repository),
      el('td', { className: 'muted' }, formatTime(review.finished_at)),
      el('td', {}, review.comment_count === null ? '–' : String(review.comment_count)),
      el('td', {}, result),
      el('td', { className: 'align-right' }, githubCell)));
    if (failed) {
      rows.push(el('tr', {}, el('td', { colspan: RECENT_COLUMN_COUNT, className: 'row-error' }, review.error)));
    }
  }
  document.getElementById('recent-rows').replaceChildren(...rows);
}

function renderHeader(status) {
  const pollMinutes = status.poll_interval_seconds / SECONDS_PER_MINUTE;
  document.getElementById('header-chips').replaceChildren(
    el('span', { className: 'chip' }, el('span', { className: 'dot' }), `${status.provider} · ${status.model}`),
    el('span', { className: 'chip' }, icon('clock', { size: 14 }), `Polls every ${pollMinutes} min`));
}

// Each refresh replaces the buttons in the tables, so the focus moves to the new button with the same key.
function restoreFocus(focusKey) {
  if (!focusKey) return;
  const button = document.querySelector(`[data-focus-key="${focusKey}"]`);
  if (button !== null) {
    button.focus();
  }
}

async function refreshStatus() {
  try {
    const status = await api('GET', '/api/status');
    const focusKey = document.activeElement.dataset.focusKey;
    renderHeader(status);
    renderRepositories(status.repositories);
    renderCurrentReview(status.current_review);
    renderQueue(status.queue);
    renderRecentReviews(status.recent_reviews);
    restoreFocus(focusKey);
    showPageError(null);
  } catch (error) {
    showPageError(`The page could not get the status from the server: ${error.message}`);
  }
}

setFormState('hint', FORM_HINT);
refreshStatus();
setInterval(refreshStatus, STATUS_REFRESH_MS);
