const SVG_NAMESPACE = 'http://www.w3.org/2000/svg';
const CIRCLE_PATH = 'M21 12a9 9 0 1 1-18 0a9 9 0 1 1 18 0';
const MILLISECONDS_PER_SECOND = 1000;
const SECONDS_PER_MINUTE = 60;
const SECONDS_PER_HOUR = 3600;
const SECONDS_PER_DAY = 86400;

const ICON_PATHS = {
  plus: ['M12 5v14M5 12h14'],
  refresh: ['M21 12a9 9 0 1 1-3-6.7L21 8', 'M21 3v5h-5'],
  pause: ['M9 5v14M15 5v14'],
  play: ['M7 5l12 7-12 7z'],
  trash: ['M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3'],
  spinner: ['M21 12a9 9 0 1 1-9-9'],
  check: ['M5 12l5 5 9-10'],
  checkCircle: [CIRCLE_PATH, 'M8 12l3 3 5-6'],
  circle: [CIRCLE_PATH],
  alertCircle: [CIRCLE_PATH, 'M12 8v5M12 16v.01'],
  infoCircle: [CIRCLE_PATH, 'M12 11v5M12 8v.01'],
  exclamation: ['M12 7v6M12 17v.01'],
  cross: ['M6 6l12 12M18 6L6 18'],
  clock: [CIRCLE_PATH, 'M12 7v5l3 2'],
  external: ['M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5'],
  back: ['M15 6l-6 6 6 6'],
};

function el(tag, attributes = {}, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (value === null || value === undefined || value === false) {
      continue;
    }
    if (name.startsWith('on')) {
      element.addEventListener(name.slice(2).toLowerCase(), value);
    } else if (name === 'className') {
      element.className = value;
    } else {
      element.setAttribute(name, value === true ? '' : value);
    }
  }
  const visibleChildren = children.flat().filter((child) => child !== null && child !== undefined && child !== false);
  element.append(...visibleChildren);
  return element;
}

function icon(name, { size = 16, strokeWidth = 2, spin = false } = {}) {
  const svg = document.createElementNS(SVG_NAMESPACE, 'svg');
  svg.setAttribute('width', size);
  svg.setAttribute('height', size);
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', strokeWidth);
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('stroke-linejoin', 'round');
  svg.setAttribute('aria-hidden', 'true');
  if (spin) {
    svg.classList.add('spin');
  }
  for (const pathData of ICON_PATHS[name]) {
    const path = document.createElementNS(SVG_NAMESPACE, 'path');
    path.setAttribute('d', pathData);
    svg.append(path);
  }
  return svg;
}

function pill(text, variant, pillIcon = null) {
  return el('span', { className: `pill pill-${variant}` }, pillIcon, text);
}

async function api(method, path, body) {
  const options = { method, headers: {} };
  if (body !== undefined) {
    options.headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  if (response.status === 202 || response.status === 204) {
    return null;
  }
  const data = await response.json();
  if (!response.ok) {
    throw new Error(data.error);
  }
  return data;
}

function formatAgo(isoTime) {
  if (!isoTime) return '–';
  const seconds = Math.max(0, Math.round((Date.now() - Date.parse(isoTime)) / MILLISECONDS_PER_SECOND));
  if (seconds < SECONDS_PER_MINUTE) {
    return `${seconds} s ago`;
  }
  if (seconds < SECONDS_PER_HOUR) {
    return `${Math.floor(seconds / SECONDS_PER_MINUTE)} min ago`;
  }
  if (seconds < SECONDS_PER_DAY) {
    return `${Math.floor(seconds / SECONDS_PER_HOUR)} h ago`;
  }
  return `${Math.floor(seconds / SECONDS_PER_DAY)} d ago`;
}

function formatDuration(milliseconds) {
  const totalSeconds = Math.max(0, Math.round(milliseconds / MILLISECONDS_PER_SECOND));
  const minutes = Math.floor(totalSeconds / SECONDS_PER_MINUTE);
  const seconds = totalSeconds % SECONDS_PER_MINUTE;
  if (minutes === 0) {
    return `${seconds} s`;
  }
  return `${minutes} min ${seconds} s`;
}

function formatTime(isoTime) {
  if (!isoTime) return '–';
  const time = new Date(isoTime);
  const clock = time.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  if (time.toDateString() === new Date().toDateString()) {
    return clock;
  }
  return `${time.toLocaleDateString()} ${clock}`;
}
