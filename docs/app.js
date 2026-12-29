'use strict';

(function () {
  const root = document.documentElement;
  const toggleBtn = document.getElementById('theme-toggle');
  const themeIcon = document.getElementById('theme-icon');
  const themeLabel = document.getElementById('theme-label');
  const previewImg = document.getElementById('preview-img');
  const previewTag = document.getElementById('preview-mode-tag');
  const copyAppImageBtn = document.getElementById('copy-appimage-cmd');
  const copyDebBtn = document.getElementById('copy-deb-cmd');
  const heroDebCode = document.getElementById('cmd-hero-deb');

  function applyTheme(mode) {
    const clean = mode === 'light' ? 'light' : 'dark';
    root.setAttribute('data-theme', clean);
    if (themeIcon) themeIcon.textContent = clean === 'dark' ? '☀' : '☾';
    if (themeLabel) themeLabel.textContent = clean === 'dark' ? 'Light' : 'Dark';
    if (previewImg) {
      previewImg.src = clean === 'dark' ? './preview-dark.png' : './preview-light.png';
    }
    if (previewTag) {
      previewTag.textContent = clean === 'dark' ? 'Dark Theme' : 'Light Theme';
    }
    try {
      localStorage.setItem('dev-web-theme', clean);
    } catch (_) {}
  }

  let savedTheme = 'dark';
  try {
    savedTheme = localStorage.getItem('dev-web-theme') || 'dark';
  } catch (_) {}
  applyTheme(savedTheme);

  if (toggleBtn) {
    toggleBtn.addEventListener('click', function () {
      const cur = root.getAttribute('data-theme') === 'light' ? 'dark' : 'light';
      applyTheme(cur);
    });
  }

  // Interactive Install Method Radio Switcher
  const radioPills = document.querySelectorAll('.radio-pill');
  const panes = {
    'appimage': document.getElementById('pane-appimage'),
    'deb-gui': document.getElementById('pane-deb-gui'),
    'deb-cli': document.getElementById('pane-deb-cli')
  };

  function selectMethod(method) {
    radioPills.forEach(function (pill) {
      const isMatch = pill.getAttribute('data-method') === method;
      pill.classList.toggle('active', isMatch);
      const input = pill.querySelector('input[type="radio"]');
      if (input) input.checked = isMatch;
    });
    Object.keys(panes).forEach(function (key) {
      if (panes[key]) {
        panes[key].classList.toggle('hidden', key !== method);
      }
    });
  }

  radioPills.forEach(function (pill) {
    pill.addEventListener('click', function () {
      const m = pill.getAttribute('data-method');
      if (m) selectMethod(m);
    });
  });

  // Resolve live origin URLs so copy-paste commands always point to the exact hosted binaries
  const isHttp = window.location.protocol === 'http:' || window.location.protocol === 'https:';
  const isGhPages = window.location.hostname.endsWith('github.io');
  const ghBase = 'https://github.com/wedreampossible/dev-utilities/releases/download/v1.1.0/';
  const appImageUrl = (isHttp && !isGhPages)
    ? new URL('./DEV-UTILITIES-1.1.0-x86_64.AppImage', window.location.href).href
    : ghBase + 'DEV-UTILITIES-1.1.0-x86_64.AppImage';
  const debUrl = (isHttp && !isGhPages)
    ? new URL('./dev-utilities_1.1.0_amd64.deb', window.location.href).href
    : ghBase + 'dev-utilities_1.1.0_amd64.deb';
  if (isGhPages) {
    document.querySelectorAll('a[href="./DEV-UTILITIES-1.1.0-x86_64.AppImage"]').forEach(function (a) { a.href = appImageUrl; });
    document.querySelectorAll('a[href="./dev-utilities_1.1.0_amd64.deb"]').forEach(function (a) { a.href = debUrl; });
  }

  if (heroDebCode) {
    heroDebCode.textContent =
      'curl -fLO ' + debUrl + '\n' +
      'sudo apt install -y ./dev-utilities_1.1.0_amd64.deb\n' +
      'dev-utilities';
  }

  async function copyText(text, btn, originalLabel) {
    let ok = false;
    try {
      await navigator.clipboard.writeText(text);
      ok = true;
    } catch (_) {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      try {
        ok = document.execCommand('copy');
      } catch (_) {}
      document.body.removeChild(ta);
    }
    if (btn) {
      btn.textContent = ok ? 'Copied ✓' : 'Copy failed';
      setTimeout(function () {
        btn.textContent = originalLabel;
      }, 1800);
    }
  }

  if (copyAppImageBtn) {
    const orig = copyAppImageBtn.textContent;
    copyAppImageBtn.addEventListener('click', function () {
      const cmd =
        'curl -fLO ' + appImageUrl + ' && chmod +x DEV-UTILITIES-1.1.0-x86_64.AppImage && ./DEV-UTILITIES-1.1.0-x86_64.AppImage';
      copyText(cmd, copyAppImageBtn, orig);
    });
  }

  if (copyDebBtn) {
    const orig = copyDebBtn.textContent;
    copyDebBtn.addEventListener('click', function () {
      const cmd =
        'curl -fLO ' + debUrl + ' && sudo apt install -y ./dev-utilities_1.1.0_amd64.deb && dev-utilities';
      copyText(cmd, copyDebBtn, orig);
    });
  }

  document.querySelectorAll('.btn-copy').forEach(function (btn) {
    const orig = btn.textContent;
    btn.addEventListener('click', function () {
      const targetId = btn.getAttribute('data-copy-target');
      const targetEl = targetId ? document.getElementById(targetId) : null;
      if (targetEl) {
        copyText(targetEl.textContent.trim(), btn, orig);
      }
    });
  });
})();
