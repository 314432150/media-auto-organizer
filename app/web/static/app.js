(function () {
  'use strict';

  const STATUS_LABELS = {
    DISCOVERED: '已发现',
    STABILIZING: '等待稳定',
    READY: '就绪',
    ANALYZING: '分析中',
    CLASSIFIED: '已分类',
    ARCHIVING: '归档中',
    ARCHIVED: '已归档',
    REVIEW_REQUIRED: '需人工审核',
    FAILED: '失败',
    DUPLICATE: '重复',
    DRY_RUN: 'Dry Run 演练',
  };

  const STATUS_TONES = {
    DISCOVERED: 'neutral',
    STABILIZING: 'info',
    READY: 'info',
    ANALYZING: 'info',
    CLASSIFIED: 'primary',
    ARCHIVING: 'warning',
    ARCHIVED: 'success',
    REVIEW_REQUIRED: 'warning',
    FAILED: 'danger',
    DUPLICATE: 'danger',
    DRY_RUN: 'info',
  };

  const TASK_STATUS_LABELS = {
    PENDING: '待审核',
    APPROVED: '已通过',
    REJECTED: '已拒绝',
    SUPERSEDED: '已失效',
  };

  const TASK_STATUS_TONES = {
    PENDING: 'warning',
    APPROVED: 'success',
    REJECTED: 'danger',
    SUPERSEDED: 'neutral',
  };

  const REVIEW_TABS = [
    ['PENDING', '待审核'],
    ['ALL', '全部'],
    ['APPROVED', '已通过'],
    ['REJECTED', '已拒绝'],
    ['SUPERSEDED', '已失效'],
  ];

  const SETTINGS_TABS = [
    ['general', '运行与扫描'],
    ['recognition', '识别与规则'],
    ['account', '账号安全'],
    ['system', '目录与说明'],
  ];

  const ITEM_STATUS_OPTIONS = [
    'ALL',
    'REVIEW_REQUIRED',
    'CLASSIFIED',
    'DRY_RUN',
    'ARCHIVED',
    'ARCHIVING',
    'FAILED',
    'DUPLICATE',
    'STABILIZING',
    'READY',
    'ANALYZING',
  ];

  const VIEW_PATHS = {
    overview: '/dashboard',
    reviews: '/reviews',
    items: '/items',
    settings: '/settings',
  };

  const PROTECTED_PATHS = ['/dashboard', '/reviews', '/items', '/settings'];

  const state = {
    user: null,
    view: 'overview',
    reviewStatus: 'PENDING',
    itemStatus: 'ALL',
    settingsTab: 'general',
    detail: null,
    overview: null,
    modalOpen: false,
  };

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const byId = (id) => document.getElementById(id);

  function escapeHtml(value) {
    if (value === null || value === undefined) return '';
    return String(value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function attr(value) {
    return escapeHtml(value);
  }

  function fmtTime(value) {
    if (!value) return '-';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return date.toLocaleString('zh-CN', { hour12: false });
  }

  function normalizeEmpty(value) {
    const text = String(value || '').trim();
    return text ? text : null;
  }

  const EYE_ICON = `<svg class="icon-eye" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8Z"/><circle cx="12" cy="12" r="3"/></svg>`;
  const EYE_OFF_ICON = `<svg class="icon-eye-off" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M17.94 17.94A10.94 10.94 0 0 1 12 20c-7 0-11-8-11-8a18.5 18.5 0 0 1 5.06-5.94M9.9 4.24A10.94 10.94 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24"/><line x1="1" y1="1" x2="23" y2="23"/></svg>`;

  function enhancePasswordInputs(root) {
    $$('input[type="password"]', root || document).forEach((input) => {
      if (input.dataset.eyeEnhanced === '1') return;
      input.dataset.eyeEnhanced = '1';
      const wrapper = document.createElement('div');
      wrapper.className = 'password-wrap';
      input.parentNode.insertBefore(wrapper, input);
      wrapper.appendChild(input);

      const toggle = document.createElement('button');
      toggle.type = 'button';
      toggle.className = 'password-toggle';
      toggle.setAttribute('aria-label', '显示密码');
      toggle.title = '显示密码';
      toggle.innerHTML = EYE_ICON + EYE_OFF_ICON;
      toggle.addEventListener('click', () => {
        const visible = input.type === 'password';
        input.type = visible ? 'text' : 'password';
        toggle.classList.toggle('is-visible', visible);
        toggle.setAttribute('aria-label', visible ? '隐藏密码' : '显示密码');
        toggle.title = visible ? '隐藏密码' : '显示密码';
      });
      wrapper.appendChild(toggle);
    });
  }

  function resetPasswordVisibility(root) {
    $$('.password-toggle.is-visible', root || document).forEach((toggle) => {
      const input = toggle.closest('.password-wrap')?.querySelector('input');
      if (input) input.type = 'password';
      toggle.classList.remove('is-visible');
      toggle.setAttribute('aria-label', '显示密码');
      toggle.title = '显示密码';
    });
  }

  const SETTINGS_COLLAPSED_KEY = 'mao-settings-collapsed-v1';

  function readSettingsCollapsed() {
    try {
      const raw = window.localStorage.getItem(SETTINGS_COLLAPSED_KEY);
      const parsed = raw ? JSON.parse(raw) : {};
      return parsed && typeof parsed === 'object' ? parsed : {};
    } catch (err) {
      return {};
    }
  }

  function writeSettingsCollapsed(state) {
    try {
      window.localStorage.setItem(SETTINGS_COLLAPSED_KEY, JSON.stringify(state));
    } catch (err) {
      // localStorage 不可用时仅保持当前页面内状态
    }
  }

  function enhanceCollapsibleSections(root) {
    const collapsedState = readSettingsCollapsed();
    $$('.settings-section', root || document).forEach((card, index) => {
      if (card.dataset.collapsibleReady === '1') return;
      const header = Array.from(card.children).find((child) =>
        child.classList && child.classList.contains('section-head'),
      );
      if (!header) return;
      card.dataset.collapsibleReady = '1';
      const titleText =
        header.querySelector('h2, h3')?.textContent?.trim() || `block-${index}`;
      const key = card.id || `section:${titleText}`;
      const headerChildren = Array.from(header.children);
      const titleNode = headerChildren.find(
        (child) =>
          !child.classList.contains('collapse-toggle') &&
          !child.classList.contains('section-head-actions') &&
          !child.classList.contains('feature-head-actions'),
      );
      if (titleNode) titleNode.classList.add('section-head-title');
      let actions = headerChildren
        .slice(1)
        .find(
          (child) =>
            child.classList.contains('section-head-actions') ||
            child.classList.contains('feature-head-actions'),
        );
      if (!actions) {
        actions = document.createElement('div');
        actions.className = 'section-head-actions';
      }
      headerChildren.slice(1).forEach((node) => {
        if (node !== actions && node !== titleNode) actions.appendChild(node);
      });
      if (!actions.parentNode) header.appendChild(actions);
      const toggle = document.createElement('button');
      toggle.type = 'button';
      toggle.className = 'collapse-toggle';
      toggle.dataset.collapseKey = key;
      actions.appendChild(toggle);

      const hasStored = Object.prototype.hasOwnProperty.call(collapsedState, key);
      const defaultCollapsed = card.dataset.defaultCollapsed === '1';
      const apply = (isCollapsed) => {
        card.classList.toggle('is-collapsed', isCollapsed);
        toggle.setAttribute('aria-expanded', String(!isCollapsed));
        toggle.setAttribute('aria-label', isCollapsed ? '展开区块' : '收起区块');
        toggle.title = isCollapsed ? '展开区块' : '收起区块';
        toggle.innerHTML = `<span class="collapse-chevron" aria-hidden="true">${isCollapsed ? '▸' : '▾'}</span>`;
      };
      apply(hasStored ? Boolean(collapsedState[key]) : defaultCollapsed);
      toggle.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        const next = !card.classList.contains('is-collapsed');
        const state = readSettingsCollapsed();
        state[key] = next;
        writeSettingsCollapsed(state);
        apply(next);
      });
    });
  }

  function badge(text, tone) {
    return `<span class="pill pill-${tone || 'neutral'}">${escapeHtml(text)}</span>`;
  }

  function statusBadge(status) {
    return badge(STATUS_LABELS[status] || status || '-', STATUS_TONES[status] || 'neutral');
  }

  function taskStatusBadge(status) {
    return badge(TASK_STATUS_LABELS[status] || status || '-', TASK_STATUS_TONES[status] || 'neutral');
  }

  function toast(message, tone) {
    const root = byId('toast-root');
    const node = document.createElement('div');
    node.className = `toast${tone ? ` tone-${tone}` : ''}`;
    node.textContent = message;
    root.appendChild(node);
    window.setTimeout(() => {
      node.style.opacity = '0';
      node.style.transform = 'translateY(6px)';
      node.style.transition = 'opacity .2s, transform .2s';
      window.setTimeout(() => node.remove(), 220);
    }, 3600);
  }

  function showLoading(container, text) {
    container.innerHTML = `<div class="loading"><div class="spinner"></div>${escapeHtml(text || '加载中…')}</div>`;
  }

  function showEmpty(container, title, detail) {
    container.innerHTML = `<div class="card empty-state"><strong>${escapeHtml(title)}</strong><span>${escapeHtml(detail || '')}</span></div>`;
  }

  async function api(path, options = {}) {
    const opts = { credentials: 'same-origin', ...options, headers: { Accept: 'application/json', ...(options.headers || {}) } };
    if (opts.body !== undefined && typeof opts.body !== 'string') {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(opts.body);
    }
    const response = await fetch(path, opts).catch((err) => {
      if (err && err.name === 'AbortError') {
        const error = new Error('请求已取消');
        error.name = 'AbortError';
        error.status = 0;
        throw error;
      }
      const error = new Error('无法连接服务，请确认容器运行正常或检查网络后重试');
      error.status = 0;
      error.cause = err;
      throw error;
    });
    let payload = null;
    const contentType = response.headers.get('content-type') || '';
    if (contentType.includes('application/json')) {
      payload = await response.json().catch(() => null);
    }
    if (!response.ok) {
      const detail = payload && payload.detail ? (typeof payload.detail === 'string' ? payload.detail : JSON.stringify(payload.detail)) : `请求失败 (${response.status})`;
      if (response.status === 401 && path !== '/api/login' && path !== '/api/me') {
        handleUnauthorized();
      }
      const error = new Error(detail);
      error.status = response.status;
      throw error;
    }
    return payload;
  }

  function handleUnauthorized() {
    state.user = null;
    showLoginWithNext('会话已过期，请重新登录');
  }

  function showLoginWithNext(message) {
    const currentPath = normalizePath(window.location.pathname);
    let next = null;
    if (currentPath === '/login') {
      next = normalizeNext(new URLSearchParams(window.location.search).get('next'));
    } else if (currentPath !== '/') {
      next = normalizeNext(window.location.pathname + window.location.search);
    }
    const target = next ? `/login?next=${encodeURIComponent(next)}` : '/login';
    window.history.replaceState({ view: 'login' }, '', target);
    state.view = 'login';
    closeModal();
    showLoginView();
    if (message) {
      const error = byId('login-error');
      error.textContent = message;
      error.hidden = false;
    }
  }

  function showLoginView() {
    byId('app-view').hidden = true;
    byId('login-view').hidden = false;
    const error = byId('login-error');
    error.hidden = true;
    const input = byId('login-username');
    if (input) input.focus();
  }

  function showAppView() {
    byId('login-view').hidden = true;
    byId('app-view').hidden = false;
    const name = state.user || 'admin';
    byId('user-name').textContent = name;
    byId('user-avatar').textContent = name.slice(0, 1).toUpperCase();
  }

  function setPageHeader(title, subtitle) {
    byId('page-title').textContent = title;
    byId('page-subtitle').textContent = subtitle;
  }

  function updateDryRunPill(dryRun) {
    const pill = byId('dry-run-pill');
    pill.textContent = dryRun ? 'Dry Run 模式' : '正式归档模式';
    pill.className = `pill ${dryRun ? 'pill-info' : 'pill-success'}`;
  }

  function updatePendingBadge(count) {
    const badgeNode = byId('nav-pending-badge');
    if (count > 0) {
      badgeNode.textContent = count > 99 ? '99+' : String(count);
      badgeNode.hidden = false;
    } else {
      badgeNode.hidden = true;
    }
  }

  function bindLogin() {
    byId('login-form').addEventListener('submit', async (event) => {
      event.preventDefault();
      const error = byId('login-error');
      const button = byId('login-submit');
      error.hidden = true;
      const username = byId('login-username').value.trim();
      const password = byId('login-password').value;
      if (!username || !password) {
        error.textContent = '请输入用户名和密码';
        error.hidden = false;
        return;
      }
      button.disabled = true;
      button.textContent = '登录中…';
      try {
        const remember = Boolean(byId('login-remember')?.checked);
        const result = await api('/api/login', { method: 'POST', body: { username, password, remember } });
        state.user = result.username;
        byId('login-password').value = '';
        resetPasswordVisibility(byId('login-form'));
        const nextParam = new URLSearchParams(window.location.search).get('next');
        const target = normalizeNext(nextParam) || '/dashboard';
        window.history.replaceState({ view: 'post-login' }, '', target);
        readRouteIntoState();
        showAppView();
        applyView(state.view);
        await refreshOverviewQuiet();
        await loadCurrentView();
        toast('登录成功', 'success');
      } catch (err) {
        error.textContent = err.message || '登录失败';
        error.hidden = false;
      } finally {
        button.disabled = false;
        button.textContent = '登录';
      }
    });

    const forgotBtn = byId('forgot-password-btn');
    const forgotPanel = byId('forgot-password-panel');
    const forgotClose = byId('forgot-password-close');
    if (forgotBtn && forgotPanel) {
      const setForgotOpen = (open) => {
        forgotPanel.hidden = !open;
        forgotBtn.setAttribute('aria-expanded', String(open));
      };
      forgotBtn.addEventListener('click', () => {
        setForgotOpen(forgotPanel.hidden);
      });
      if (forgotClose) {
        forgotClose.addEventListener('click', () => setForgotOpen(false));
      }
    }
  }

  function bindShell() {
    $$('.nav-item').forEach((button) => {
      button.addEventListener('click', () => switchView(button.dataset.view));
    });
    byId('refresh-btn').addEventListener('click', () => {
      refreshOverviewQuiet();
      loadCurrentView();
    });
    byId('logout-btn').addEventListener('click', async () => {
      try {
        await api('/api/logout', { method: 'POST' });
      } catch (err) {
        // 忽略登出网络错误，直接回到登录页
      }
      state.user = null;
      state.view = 'login';
      state.reviewStatus = 'PENDING';
      state.itemStatus = 'ALL';
      state.settingsTab = 'general';
      window.history.replaceState({ view: 'login' }, '', '/login');
      closeModal();
      showLoginView();
      toast('已退出登录');
    });
    window.addEventListener('popstate', () => {
      readRouteIntoState();
      if (state.view === 'login') {
        if (state.user) {
          const next = normalizeNext(new URLSearchParams(window.location.search).get('next')) || '/dashboard';
          window.history.replaceState({ view: 'route' }, '', next);
          readRouteIntoState();
          closeModal();
          applyView(state.view);
          loadCurrentView();
        } else {
          closeModal();
          showLoginView();
        }
        return;
      }
      if (state.user) {
        closeModal();
        applyView(state.view);
        loadCurrentView();
      } else {
        showLoginWithNext(null);
      }
    });
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && state.modalOpen) closeModal();
    });
    document.addEventListener('input', (event) => {
      const target = event.target;
      if (!(target instanceof HTMLInputElement)) return;
      if (target.matches('input[data-weight-range]')) {
        const number = target.closest('.weight-item')?.querySelector('input[data-adv-path]');
        if (number) {
          number.value = target.value;
          const item = target.closest('.weight-item');
          const def = item?.querySelector('.weight-default')?.textContent || '';
          const defaultMatch = def.match(/[0-9.]+/);
          if (item && defaultMatch) {
            item.classList.toggle('is-overridden', Math.abs(Number(target.value) - Number(defaultMatch[0])) > 1e-9);
          }
        }
      } else if (target.matches('input[data-adv-type="float"]')) {
        const range = target.closest('.weight-item')?.querySelector('input[data-weight-range]');
        if (range && target.value !== '') range.value = target.value;
      }
      if (target.matches('input[data-weight-range]')) {
        const kind = target.dataset.weightRange.split('.')[0];
        syncWeightPresetFromInputs(kind);
      } else if (target.matches('input[data-adv-path]') && target.dataset.advPath.includes('.weights.')) {
        const kind = target.dataset.advPath.split('.')[0];
        syncWeightPresetFromInputs(kind);
      }
    });
  }

  function normalizePath(pathname) {
    return String(pathname || '/').replace(/\/+$/, '') || '/';
  }

  function normalizeNext(raw) {
    if (!raw || typeof raw !== 'string') return null;
    if (!raw.startsWith('/') || raw.startsWith('//')) return null;
    try {
      const url = new URL(raw, window.location.origin);
      if (url.origin !== window.location.origin) return null;
      const path = normalizePath(url.pathname);
      if (!PROTECTED_PATHS.includes(path)) return null;
      return path + url.search;
    } catch (err) {
      return null;
    }
  }

  function readRouteIntoState() {
    const path = normalizePath(window.location.pathname);
    const params = new URLSearchParams(window.location.search);
    if (path === '/login') state.view = 'login';
    else if (path === '/reviews') state.view = 'reviews';
    else if (path === '/items') state.view = 'items';
    else if (path === '/settings') state.view = 'settings';
    else state.view = 'overview';

    if (state.view === 'reviews') {
      const status = (params.get('status') || 'PENDING').toUpperCase();
      state.reviewStatus = REVIEW_TABS.some(([value]) => value === status)
        ? status
        : 'PENDING';
    }
    if (state.view === 'items') {
      const status = (params.get('status') || 'ALL').toUpperCase();
      state.itemStatus = ITEM_STATUS_OPTIONS.includes(status) ? status : 'ALL';
    }
    if (state.view === 'settings') {
      let tab = (params.get('tab') || 'general').toLowerCase();
      if (tab === 'advanced') tab = 'recognition';
      state.settingsTab = SETTINGS_TABS.some(([value]) => value === tab) ? tab : 'general';
    }
  }

  function buildUrl(view) {
    const path = VIEW_PATHS[view] || '/';
    if (view === 'reviews' && state.reviewStatus !== 'PENDING') {
      return `${path}?status=${encodeURIComponent(state.reviewStatus)}`;
    }
    if (view === 'items' && state.itemStatus !== 'ALL') {
      return `${path}?status=${encodeURIComponent(state.itemStatus)}`;
    }
    if (view === 'settings' && state.settingsTab !== 'general') {
      return `${path}?tab=${encodeURIComponent(state.settingsTab)}`;
    }
    return path;
  }

  function applyView(view) {
    $$('.nav-item').forEach((button) => {
      button.classList.toggle('is-active', button.dataset.view === view);
    });
    byId('view-overview').hidden = view !== 'overview';
    byId('view-reviews').hidden = view !== 'reviews';
    byId('view-items').hidden = view !== 'items';
    byId('view-settings').hidden = view !== 'settings';
    if (view === 'overview') setPageHeader('总览', '掌握归档与审核概览');
    if (view === 'reviews') setPageHeader('审核任务', '处理低置信度、冲突或缺失字段的条目');
    if (view === 'items') setPageHeader('媒体条目', '查看所有条目的当前状态');
    if (view === 'settings') setPageHeader('设置', '运行、识别与账号安全');
  }

  function switchView(view, options = {}) {
    if (!VIEW_PATHS[view]) return;
    closeModal();
    state.view = view;
    const targetUrl = buildUrl(view);
    const currentUrl = window.location.pathname + window.location.search;
    if (!options.replace && targetUrl !== currentUrl) {
      window.history.pushState({ view }, '', targetUrl);
    } else if (options.replace) {
      window.history.replaceState({ view }, '', targetUrl);
    }
    applyView(view);
    loadCurrentView();
  }

  function updateHistoryForFilter(view) {
    const targetUrl = buildUrl(view);
    const currentUrl = window.location.pathname + window.location.search;
    if (targetUrl !== currentUrl) {
      window.history.replaceState({ view }, '', targetUrl);
    }
  }

  async function refreshOverviewQuiet() {
    try {
      const data = await api('/api/overview');
      state.overview = data;
      updatePendingBadge(data.pending_reviews || 0);
      updateDryRunPill(Boolean(data.dry_run));
    } catch (err) {
      if (err.status !== 401) {
        // 静默失败，不打断当前页面
      }
    }
  }

  async function loadCurrentView() {
    if (state.view === 'overview') return loadOverview();
    if (state.view === 'reviews') return loadReviews();
    if (state.view === 'items') return loadItems();
    if (state.view === 'settings') return loadSettings();
  }

  async function loadOverview() {
    const container = byId('view-overview');
    showLoading(container, '正在加载概览…');
    try {
      const data = await api('/api/overview');
      state.overview = data;
      updatePendingBadge(data.pending_reviews || 0);
      updateDryRunPill(Boolean(data.dry_run));
      const counts = data.status_counts || {};
      const pending = data.pending_reviews || 0;
      const classified = (counts.CLASSIFIED || 0) + (counts.DRY_RUN || 0);
      const archived = counts.ARCHIVED || 0;
      const problems = (counts.FAILED || 0) + (counts.DUPLICATE || 0);
      const active = (counts.STABILIZING || 0) + (counts.READY || 0) + (counts.ANALYZING || 0) + (counts.ARCHIVING || 0);

      const orderedStatuses = [
        'REVIEW_REQUIRED',
        'CLASSIFIED',
        'DRY_RUN',
        'ARCHIVED',
        'STABILIZING',
        'READY',
        'ANALYZING',
        'ARCHIVING',
        'FAILED',
        'DUPLICATE',
        'DISCOVERED',
      ];
      const maxCount = Math.max(1, ...orderedStatuses.map((key) => counts[key] || 0));
      const distributionHtml = orderedStatuses
        .filter((key) => (counts[key] || 0) > 0)
        .map((key) => {
          const value = counts[key] || 0;
          const width = Math.max(4, Math.round((value / maxCount) * 100));
          return `<div class="dist-row">
            <span>${escapeHtml(STATUS_LABELS[key] || key)}</span>
            <div class="dist-bar"><span style="width:${width}%"></span></div>
            <span class="dist-count">${value}</span>
          </div>`;
        })
        .join('');

      container.innerHTML = `
        <div class="stats-grid">
          <div class="card stat-card ${pending ? 'tone-warning' : 'tone-info'}">
            <div class="stat-label">待审核任务</div>
            <div class="stat-value">${pending}</div>
            <div class="stat-foot">需要人工确认或补充信息</div>
          </div>
          <div class="card stat-card tone-info">
            <div class="stat-label">已分类 / Dry Run</div>
            <div class="stat-value">${classified}</div>
            <div class="stat-foot">${active ? `另有 ${active} 个条目处理中` : '等待正式归档或演练结果'}</div>
          </div>
          <div class="card stat-card tone-success">
            <div class="stat-label">已归档</div>
            <div class="stat-value">${archived}</div>
            <div class="stat-foot">已安全移入媒体库</div>
          </div>
          <div class="card stat-card ${problems ? 'tone-danger' : 'tone-info'}">
            <div class="stat-label">失败 / 重复</div>
            <div class="stat-value">${problems}</div>
            <div class="stat-foot">${problems ? '建议查看条目详情或日志' : '当前没有异常'}</div>
          </div>
        </div>

        ${data.dry_run ? `<div class="card panel" style="border-color: color-mix(in srgb, var(--info) 30%, var(--border));">
          <div class="section-head" style="margin-bottom:4px">
            <h2>当前为 Dry Run 预览模式</h2>
            ${badge('不会移动文件', 'info')}
          </div>
          <p class="muted" style="margin:0;font-size:13.5px">审核通过只会生成归档计划与 SHA-256 校验值；确认无误后可在「设置」页切换为正式运行（也可以修改持久化配置 <code>general.dry_run: false</code> 与 <code>.env</code> 的 <code>DOWNLOADS_MODE=rw</code> 并重建容器）。</p>
        </div>` : ''}

        <div class="card panel">
          <div class="section-head">
            <div>
              <h2>状态分布</h2>
              <p class="hint">共 ${data.total_items || 0} 个媒体条目</p>
            </div>
            <button class="btn btn-primary btn-sm" id="overview-go-reviews" type="button">${pending ? `处理 ${pending} 个审核任务` : '查看审核任务'}</button>
          </div>
          ${distributionHtml ? `<div class="distribution">${distributionHtml}</div>` : '<div class="empty-state" style="padding:24px"><strong>还没有媒体条目</strong><span>扫描下载目录后，条目会出现在这里。</span></div>'}
        </div>
      `;

      const goReviews = byId('overview-go-reviews');
      if (goReviews) goReviews.addEventListener('click', () => switchView('reviews'));
    } catch (err) {
      if (err.status !== 401) {
        showEmpty(container, '概览加载失败', err.message || '请稍后重试');
      }
    }
  }

  async function loadReviews() {
    const container = byId('view-reviews');
    showLoading(container, '正在加载审核任务…');
    try {
      const data = await api(`/api/reviews?status=${encodeURIComponent(state.reviewStatus)}`);
      const items = data.items || [];
      updatePendingBadge(items.filter((item) => item.status === 'PENDING').length || (state.reviewStatus === 'PENDING' ? items.length : state.overview ? state.overview.pending_reviews : 0));

      const tabsHtml = REVIEW_TABS.map(([value, label]) => {
        return `<button type="button" data-review-tab="${value}" class="${value === state.reviewStatus ? 'is-active' : ''}">${escapeHtml(label)}</button>`;
      }).join('');

      const cardsHtml = items.length
        ? `<div class="list-stack">${items
            .map((task) => {
              const mediaType = task.suggested_type || task.item_media_type || '-';
              const suggestedName = task.suggested_title || '（暂无建议名称）';
              const isPending = task.status === 'PENDING';
              return `<article class="card review-card" data-task-card="${task.id}">
                <div class="review-top">
                  <div class="review-title">
                    <span class="review-id">#${task.id}</span>
                    ${taskStatusBadge(task.status)}
                    <span class="review-name">${escapeHtml(suggestedName)}</span>
                    ${badge(mediaType, 'neutral')}
                    ${task.item_media_type && task.item_media_type !== mediaType ? badge(`原类型 ${task.item_media_type}`, 'neutral') : ''}
                  </div>
                  <button class="btn ${isPending ? 'btn-primary' : 'btn-outline'} btn-sm" data-open-task="${task.id}" type="button">${isPending ? '查看并处理' : '查看详情'}</button>
                </div>
                <div class="review-path">条目 #${task.media_item_id} · ${escapeHtml(task.item_source_path)}</div>
                <div class="review-reason">${escapeHtml(task.reason)}</div>
                <div class="item-meta">
                  <span>创建：${escapeHtml(fmtTime(task.created_at))}</span>
                  ${task.resolved_at ? `<span>处理：${escapeHtml(fmtTime(task.resolved_at))}</span>` : ''}
                </div>
              </article>`;
            })
            .join('')}</div>`
        : `<div class="card empty-state"><strong>${state.reviewStatus === 'PENDING' ? '没有待审核任务' : '没有匹配的审核任务'}</strong><span>${state.reviewStatus === 'PENDING' ? '低置信度、冲突或缺失信息的条目会出现在这里。' : '可以切换上方筛选条件查看其他状态。'}</span></div>`;

      container.innerHTML = `
        <div class="section-head">
          <div class="filter-tabs" role="tablist" aria-label="审核任务筛选">${tabsHtml}</div>
        </div>
        ${cardsHtml}
      `;

      $$('[data-review-tab]', container).forEach((button) => {
        button.addEventListener('click', () => {
          state.reviewStatus = button.dataset.reviewTab;
          updateHistoryForFilter('reviews');
          loadReviews();
        });
      });
      $$('[data-open-task]', container).forEach((button) => {
        button.addEventListener('click', () => openReview(Number(button.dataset.openTask)));
      });
    } catch (err) {
      if (err.status !== 401) {
        showEmpty(container, '审核任务加载失败', err.message || '请稍后重试');
      }
    }
  }

  function openModal(html) {
    const root = byId('modal-root');
    root.innerHTML = html;
    root.hidden = false;
    state.modalOpen = true;
    document.body.style.overflow = 'hidden';
  }

  function closeModal() {
    const root = byId('modal-root');
    root.hidden = true;
    root.innerHTML = '';
    state.modalOpen = false;
    state.detail = null;
    document.body.style.overflow = '';
  }

  async function openReview(taskId) {
    openModal(`<div class="modal"><div class="loading"><div class="spinner"></div>正在加载任务 #${taskId}…</div></div>`);
    try {
      const detail = await api(`/api/reviews/${taskId}`);
      state.detail = detail;
      renderReviewModal(detail);
    } catch (err) {
      closeModal();
      if (err.status !== 401) toast(err.message || '加载审核详情失败', 'error');
    }
  }

  function renderReviewModal(detail) {
    const task = detail.task || {};
    const item = detail.item || {};
    const files = detail.files || [];
    const logs = detail.logs || [];
    const pending = task.status === 'PENDING';
    const mediaType = item.media_type === 'JAV' ? 'JAV' : 'CAT3';
    const filesHtml = files.length
      ? files
          .map((file) => {
            const role = file.is_primary ? '主视频' : file.file_type || '伴随';
            return `<div class="file-row">
              ${badge(role, file.is_primary ? 'primary' : 'neutral')}
              <span class="file-path">${escapeHtml(file.source_path)}</span>
              <span class="file-meta">${escapeHtml(file.file_size)} B${file.sha256 ? ` · sha256 ${escapeHtml(String(file.sha256).slice(0, 12))}…` : ''}</span>
            </div>`;
          })
          .join('')
      : '<div class="muted">没有文件记录</div>';

    const logsHtml = logs.length
      ? `<div class="file-list">${logs
          .map((log) => `<div class="file-row">
            <span class="file-meta">${escapeHtml(fmtTime(log.created_at))}</span>
            ${badge(log.operation, 'neutral')}
            <span class="file-path">${escapeHtml(log.result || '')}${log.error_message ? ` · ${escapeHtml(log.error_message)}` : ''}</span>
          </div>`)
          .join('')}</div>`
      : '';

    const editHtml = pending
      ? `<div class="modal-section">
          <h3>审核修改</h3>
          <form id="review-edit-form" novalidate>
            <div class="edit-grid">
              <label class="field" for="edit-type"><span>媒体类型</span>
                <select id="edit-type">
                  <option value="CAT3" ${mediaType === 'CAT3' ? 'selected' : ''}>CAT3</option>
                  <option value="JAV" ${mediaType === 'JAV' ? 'selected' : ''}>JAV</option>
                </select>
              </label>
              <label class="field" for="edit-code"><span>JAV 番号</span>
                <input id="edit-code" autocomplete="off" placeholder="例如 SSNI-378" value="${attr(item.media_code || '')}">
              </label>
              <label class="field" for="edit-chinese"><span>中文片名</span>
                <input id="edit-chinese" autocomplete="off" placeholder="例如 苹果" value="${attr(item.chinese_title || '')}">
              </label>
              <label class="field" for="edit-english"><span>英文片名</span>
                <input id="edit-english" autocomplete="off" placeholder="例如 The Dreamers" value="${attr(item.english_title || '')}">
              </label>
              <label class="field" for="edit-year"><span>年份</span>
                <input id="edit-year" inputmode="numeric" placeholder="例如 2007" value="${attr(item.year !== null && item.year !== undefined ? item.year : '')}">
              </label>
              <label class="field" for="edit-name"><span>目标名称（可选，直接覆盖）</span>
                <input id="edit-name" autocomplete="off" placeholder="留空则自动生成（当前：${attr(item.cleaned_title || '无')}）">
                <small>填此字段会直接作为媒体文件夹与主视频基名。</small>
              </label>
            </div>
          </form>
        </div>
        <div class="modal-actions">
          <button class="btn btn-outline" id="edit-save-btn" type="button">保存修改</button>
          <div class="reject-box"><input id="reject-reason" placeholder="拒绝原因（可选）" autocomplete="off"></div>
          <button class="btn btn-danger" id="reject-btn" type="button">拒绝</button>
          <button class="btn btn-success" id="approve-btn" type="button">通过并归档</button>
        </div>`
      : `<div class="modal-section">
          <div class="review-reason">该审核任务已处理（${escapeHtml(TASK_STATUS_LABELS[task.status] || task.status)}），仅可查看记录。</div>
        </div>`;

    openModal(`<div class="modal" role="dialog" aria-modal="true" aria-labelledby="modal-title">
      <div class="modal-head">
        <div>
          <h2 id="modal-title">审核任务 #${task.id}</h2>
          <p>${escapeHtml(item.original_name || item.source_path || '')}</p>
        </div>
        <button class="icon-btn" id="modal-close" type="button" aria-label="关闭">×</button>
      </div>

      <div class="modal-section">
        <h3>任务信息</h3>
        <dl class="kv-grid">
          <div class="kv"><dt>任务状态</dt><dd>${taskStatusBadge(task.status)}</dd></div>
          <div class="kv"><dt>建议类型</dt><dd>${escapeHtml(task.suggested_type || '-')}</dd></div>
          <div class="kv"><dt>建议名称</dt><dd>${escapeHtml(task.suggested_title || '-')}</dd></div>
          <div class="kv"><dt>建议目标</dt><dd>${escapeHtml(task.suggested_target || '-')}</dd></div>
          <div class="kv"><dt>创建时间</dt><dd>${escapeHtml(fmtTime(task.created_at))}</dd></div>
          <div class="kv"><dt>处理时间</dt><dd>${escapeHtml(task.resolved_at ? fmtTime(task.resolved_at) : '-')}</dd></div>
        </dl>
        <div class="review-reason" style="margin-top:10px">${escapeHtml(task.reason || '-')}</div>
      </div>

      <div class="modal-section">
        <h3>媒体条目 #${item.id}</h3>
        <dl class="kv-grid">
          <div class="kv"><dt>条目状态</dt><dd>${statusBadge(item.status)}</dd></div>
          <div class="kv"><dt>置信度</dt><dd>${item.confidence !== null && item.confidence !== undefined ? escapeHtml(Number(item.confidence).toFixed(2)) : '-'}</dd></div>
          <div class="kv"><dt>媒体类型</dt><dd>${escapeHtml(item.media_type || '-')}</dd></div>
          <div class="kv"><dt>标准名称</dt><dd>${escapeHtml(item.cleaned_title || '（无）')}</dd></div>
          <div class="kv"><dt>中文片名</dt><dd>${escapeHtml(item.chinese_title || '-')}</dd></div>
          <div class="kv"><dt>英文片名</dt><dd>${escapeHtml(item.english_title || '-')}</dd></div>
          <div class="kv"><dt>年份</dt><dd>${item.year !== null && item.year !== undefined ? escapeHtml(item.year) : '-'}</dd></div>
          <div class="kv"><dt>JAV 番号</dt><dd>${escapeHtml(item.media_code || '-')}</dd></div>
          <div class="kv" style="grid-column:1/-1"><dt>源路径</dt><dd>${escapeHtml(item.source_path || '-')}</dd></div>
          ${item.target_path ? `<div class="kv" style="grid-column:1/-1"><dt>目标路径</dt><dd>${escapeHtml(item.target_path)}</dd></div>` : ''}
          ${item.error_message ? `<div class="kv" style="grid-column:1/-1"><dt>错误信息</dt><dd>${escapeHtml(item.error_message)}</dd></div>` : ''}
        </dl>
      </div>

      <div class="modal-section">
        <h3>文件 (${files.length})</h3>
        <div class="file-list">${filesHtml}</div>
      </div>

      ${logsHtml ? `<div class="modal-section"><h3>最近操作日志</h3>${logsHtml}</div>` : ''}

      ${editHtml}
    </div>`);

    bindModalEvents(task.id);
  }

  function bindModalEvents(taskId) {
    const root = byId('modal-root');
    const closeButton = byId('modal-close');
    if (closeButton) closeButton.addEventListener('click', closeModal);
    root.onclick = (event) => {
      if (event.target === root) closeModal();
    };

    const saveButton = byId('edit-save-btn');
    if (!saveButton) return;

    saveButton.addEventListener('click', async () => {
      const yearRaw = byId('edit-year').value.trim();
      let yearValue = null;
      if (yearRaw !== '') {
        if (!/^\d{4}$/.test(yearRaw)) {
          toast('年份必须是四位数字', 'error');
          return;
        }
        yearValue = Number(yearRaw);
      }
      const payload = {
        media_type: byId('edit-type').value,
        chinese_title: normalizeEmpty(byId('edit-chinese').value),
        english_title: normalizeEmpty(byId('edit-english').value),
        year: yearValue,
        media_code: normalizeEmpty(byId('edit-code').value),
      };
      const nameValue = normalizeEmpty(byId('edit-name').value);
      if (nameValue) payload.name = nameValue;

      saveButton.disabled = true;
      saveButton.textContent = '保存中…';
      try {
        const result = await api(`/api/reviews/${taskId}`, { method: 'PATCH', body: payload });
        state.detail = result.detail;
        renderReviewModal(result.detail);
        toast('修改已保存', 'success');
        refreshOverviewQuiet();
        if (state.view === 'reviews') loadReviews();
      } catch (err) {
        if (err.status !== 401) toast(err.message || '保存失败', 'error');
        saveButton.disabled = false;
        saveButton.textContent = '保存修改';
      }
    });

    const approveButton = byId('approve-btn');
    approveButton.addEventListener('click', async () => {
      if (!window.confirm('确认通过审核并执行安全归档检查？Dry Run 模式下只生成演练计划。')) return;
      approveButton.disabled = true;
      approveButton.textContent = '处理中…';
      try {
        const result = await api(`/api/reviews/${taskId}/approve`, { method: 'POST' });
        const summary = result.summary || {};
        const finalStatus = result.item_status || '-';
        let tone = 'success';
        let message = `审核通过，条目状态：${STATUS_LABELS[finalStatus] || finalStatus}`;
        if (finalStatus === 'REVIEW_REQUIRED') {
          tone = 'error';
          message = '已通过审核，但安全检查发现新问题，已生成新的待审核任务';
        } else if (finalStatus === 'FAILED' || finalStatus === 'DUPLICATE') {
          tone = 'error';
          message = `审核通过，但条目状态为：${STATUS_LABELS[finalStatus] || finalStatus}`;
        } else if (summary.dry_run_planned) {
          message = `审核通过（Dry Run 演练：${summary.dry_run_planned} 组计划）`;
        } else if (summary.archived) {
          message = `审核通过并已安全归档（${summary.archived} 组）`;
        }
        toast(message, tone);
        closeModal();
        await refreshOverviewQuiet();
        await loadCurrentView();
      } catch (err) {
        if (err.status !== 401) toast(err.message || '审核通过失败', 'error');
        approveButton.disabled = false;
        approveButton.textContent = '通过并归档';
      }
    });

    const rejectButton = byId('reject-btn');
    rejectButton.addEventListener('click', async () => {
      const reason = normalizeEmpty(byId('reject-reason').value);
      if (!window.confirm('确认拒绝该审核任务？拒绝后条目不会进入归档。')) return;
      rejectButton.disabled = true;
      rejectButton.textContent = '处理中…';
      try {
        await api(`/api/reviews/${taskId}/reject`, { method: 'POST', body: { reason } });
        toast('已拒绝审核任务');
        closeModal();
        await refreshOverviewQuiet();
        await loadCurrentView();
      } catch (err) {
        if (err.status !== 401) toast(err.message || '拒绝失败', 'error');
        rejectButton.disabled = false;
        rejectButton.textContent = '拒绝';
      }
    });
  }

  async function loadItems() {
    const container = byId('view-items');
    showLoading(container, '正在加载媒体条目…');
    try {
      const data = await api(`/api/items?status=${encodeURIComponent(state.itemStatus)}`);
      const items = data.items || [];
      const counts = data.counts || {};
      const total = Object.values(counts).reduce((sum, value) => sum + Number(value || 0), 0);
      const optionsHtml = ITEM_STATUS_OPTIONS.map((status) => {
        const label = status === 'ALL' ? `全部 (${total})` : `${STATUS_LABELS[status] || status} (${counts[status] || 0})`;
        return `<option value="${status}" ${status === state.itemStatus ? 'selected' : ''}>${escapeHtml(label)}</option>`;
      }).join('');

      const cardsHtml = items.length
        ? `<div class="items-grid">${items
            .map((item) => {
              const title = item.cleaned_title || item.original_name || item.source_path;
              const meta = [];
              if (item.year !== null && item.year !== undefined) meta.push(`年份 ${item.year}`);
              if (item.media_code) meta.push(`番号 ${item.media_code}`);
              if (item.confidence !== null && item.confidence !== undefined) meta.push(`置信度 ${Number(item.confidence).toFixed(2)}`);
              if (item.updated_at) meta.push(`更新 ${fmtTime(item.updated_at)}`);
              return `<article class="card item-card">
                <div class="item-head">
                  <div class="item-title">${escapeHtml(title)}</div>
                  ${statusBadge(item.status)}
                </div>
                <div class="item-path">#${item.id} · ${escapeHtml(item.source_path)}</div>
                <div class="item-meta">
                  ${item.media_type ? `<span>类型 ${escapeHtml(item.media_type)}</span>` : ''}
                  ${meta.map((entry) => `<span>${escapeHtml(entry)}</span>`).join('')}
                </div>
                ${item.target_path ? `<div class="item-path">目标：${escapeHtml(item.target_path)}</div>` : ''}
                ${item.error_message ? `<div class="review-reason">${escapeHtml(item.error_message)}</div>` : ''}
              </article>`;
            })
            .join('')}</div>`
        : `<div class="card empty-state"><strong>没有匹配的媒体条目</strong><span>${state.itemStatus === 'ALL' ? '下载目录中的文件会在扫描稳定后出现在这里。' : '可以切换状态筛选查看其他条目。'}</span></div>`;

      container.innerHTML = `
        <div class="section-head">
          <p class="hint">显示 ${items.length} 个条目${total > items.length ? `（共 ${total} 个）` : ''}</p>
          <div class="items-toolbar">
            <label class="muted" for="item-status-select" style="font-size:13px">状态筛选</label>
            <select id="item-status-select">${optionsHtml}</select>
          </div>
        </div>
        ${cardsHtml}
      `;

      const select = byId('item-status-select');
      if (select) {
        select.addEventListener('change', () => {
          state.itemStatus = select.value;
          updateHistoryForFilter('items');
          loadItems();
        });
      }
    } catch (err) {
      if (err.status !== 401) {
        showEmpty(container, '媒体条目加载失败', err.message || '请稍后重试');
      }
    }
  }

  function renderConfigSetting(item, extraClass) {
    const key = item.key;
    const id = `config-${key}`;
    const extra = extraClass ? ` ${extraClass}` : '';
    const overrideBadge = item.override ? badge('已覆盖', 'warning') : '';
    const help = item.help ? `<small>${escapeHtml(item.help)}</small>` : '';
    const defaultNote = item.override
      ? `（默认 ${escapeHtml(Array.isArray(item.default) ? item.default.join(', ') : item.default)}）`
      : '';
    if (item.type === 'bool') {
      return `<label class="config-bool${extra}" for="${attr(id)}">
        <input type="checkbox" id="${attr(id)}" data-config-key="${attr(key)}" data-config-type="bool" ${item.value ? 'checked' : ''}>
        <span><strong>${escapeHtml(item.label)}</strong> ${overrideBadge}<br><small>${escapeHtml(item.help || '')}</small></span>
      </label>`;
    }
    if (item.type === 'list') {
      return `<label class="field${extra}" for="${attr(id)}">
        <span>${escapeHtml(item.label)} ${overrideBadge}</span>
        <textarea id="${attr(id)}" rows="5" spellcheck="false" data-config-key="${attr(key)}" data-config-type="list">${escapeHtml((item.value || []).join('\n'))}</textarea>
        <small>${escapeHtml(item.help || '')}${defaultNote ? ` ${escapeHtml(defaultNote)}` : ''}</small>
      </label>`;
    }
    const attributes = [];
    if (item.min !== undefined) attributes.push(`min="${attr(item.min)}"`);
    if (item.max !== undefined) attributes.push(`max="${attr(item.max)}"`);
    if (item.step !== undefined) attributes.push(`step="${attr(item.step)}"`);
    const unit = item.unit ? `<span class="unit">${escapeHtml(item.unit)}</span>` : '';
    return `<label class="field${extra}" for="${attr(id)}">
      <span>${escapeHtml(item.label)} ${overrideBadge}</span>
      <div class="input-with-unit">
        <input id="${attr(id)}" type="number" inputmode="decimal" ${attributes.join(' ')} value="${attr(item.value)}" data-config-key="${attr(key)}" data-config-type="${attr(item.type)}">
        ${unit}
      </div>
      ${help ? `<small>${escapeHtml(item.help || '')}${defaultNote ? ` ${escapeHtml(defaultNote)}` : ''}</small>` : defaultNote ? `<small>${escapeHtml(defaultNote)}</small>` : ''}
    </label>`;
  }

  const JAV_WEIGHT_POSITIVE = [
    ['base', '基础分', '命中候选番号时都会加上的基础分'],
    ['separator_hyphen', '连字符分隔', '标签与数字之间是 "-" 时加分（标准番号格式）'],
    ['separator_underscore', '下划线分隔', '标签与数字之间是 "_" 时加分'],
    ['separator_space', '空格分隔', '标签与数字之间是空格时加分'],
    ['separator_none', '无分隔符', '标签与数字直接相连时加分（可靠性通常最低）'],
    ['number_length_3_4', '数字 3–4 位', '番号数字为 3 或 4 位时加分（常见番号）'],
    ['number_length_other', '其他数字位数', '番号数字为其他位数时加分'],
    ['suffix_marker', '带后缀标记', '带 UC / CH / C / U 等附加标记时加分'],
  ];

  const JAV_WEIGHT_NEGATIVE = [
    ['short_label_no_separator_penalty', '短标签无分隔扣分', '两字母标签且无分隔符时扣分，降低误判概率'],
    ['domain_penalty', '域名后缀扣分', '号码后紧跟 .vip/.com 等域名后缀时扣分，避免把网站名当前缀'],
  ];

  const CAT3_WEIGHT_POSITIVE = [
    ['title_found', '识别到片名', '识别出中文或英文片名时加分'],
    ['both_titles_corroborated', '中英文互相印证', '中文片名与英文片名同时识别到时加分'],
    ['year_unique', '年份唯一', '识别到唯一年份时加分'],
    ['clean_structure', '结构清晰', '清洗过程没有未解决告警时加分'],
  ];

  const CAT3_WEIGHT_NEGATIVE = [
    ['series_prefix_penalty', '系列前缀扣分', '截断系列前缀（如"三部曲~"）时扣分'],
    ['multiple_year_penalty', '多个年份扣分', '存在多个年份候选时扣分'],
    ['unresolved_after_year_penalty', '年份后未识别扣分', '年份之后存在无法识别的片段时扣分'],
    ['tag_retained_in_title_penalty', '标签残留片名扣分', '发行/语言标签残留在片名中时扣分'],
    ['title_order_penalty', '中英文顺序异常扣分', '英文在中文前等顺序异常时扣分'],
    ['title_sanitized_penalty', '标题清洗扣分', '标题因非法字符被清洗修改时扣分'],
  ];

  let currentAdvancedDefaults = {};
  let currentTmdbEnabled = false;

  const WEIGHT_PRESET_INFO = {
    default: {
      label: '默认（推荐）',
      desc: '使用 rules.yaml 默认权重：平衡识别准确率与自动归档率，适合绝大多数情况。',
    },
    strict: {
      label: '更严格（保守）',
      desc: '加分项 ×0.8、扣分项 ×1.5（结果限制 0～1）：置信度整体降低，更多条目进入人工审核，降低误归档风险。',
    },
    loose: {
      label: '更宽松（激进）',
      desc: '加分项 ×1.2、扣分项 ×0.5（结果限制 0～1）：置信度整体提高，更多条目自动归档，但误归档风险更高。',
    },
    custom: {
      label: '自定义权重',
      desc: '当前权重与预设不一致；可展开下方详细权重手动微调，应用前请先用预览验证。',
    },
  };

  function weightEntries(kind) {
    return kind === 'jav'
      ? [...JAV_WEIGHT_POSITIVE, ...JAV_WEIGHT_NEGATIVE]
      : [...CAT3_WEIGHT_POSITIVE, ...CAT3_WEIGHT_NEGATIVE];
  }

  function computePresetWeights(kind, mode, defaults) {
    const negativeKeys = new Set(
      (kind === 'jav' ? JAV_WEIGHT_NEGATIVE : CAT3_WEIGHT_NEGATIVE).map(([key]) => key),
    );
    const result = {};
    weightEntries(kind).forEach(([key]) => {
      const base = Number(defaults && defaults[key] !== undefined ? defaults[key] : 0);
      let value = base;
      if (mode === 'strict') value = negativeKeys.has(key) ? base * 1.5 : base * 0.8;
      else if (mode === 'loose') value = negativeKeys.has(key) ? base * 0.5 : base * 1.2;
      result[key] = Math.round(Math.min(1, Math.max(0, value)) * 100) / 100;
    });
    return result;
  }

  function detectWeightPreset(kind, weights, defaults) {
    for (const mode of ['default', 'strict', 'loose']) {
      const preset = computePresetWeights(kind, mode, defaults);
      const matched = Object.keys(preset).every(
        (key) => Math.abs(Number(weights && weights[key] !== undefined ? weights[key] : NaN) - preset[key]) <= 0.005,
      );
      if (matched) return mode;
    }
    return 'custom';
  }

  function readWeightValues(kind) {
    const result = {};
    $$(`[data-adv-path^="${kind}.weights."]`).forEach((input) => {
      const parts = input.dataset.advPath.split('.');
      if (parts.length === 3 && input.dataset.advType === 'float') {
        result[parts[2]] = Number(input.value);
      }
    });
    return result;
  }

  function updateWeightOverrideStyles(kind, defaults) {
    weightEntries(kind).forEach(([key]) => {
      const number = $(`[data-adv-path="${kind}.weights.${key}"]`);
      if (!number) return;
      const item = number.closest('.weight-item');
      if (!item) return;
      const base = Number(defaults && defaults[key] !== undefined ? defaults[key] : 0);
      item.classList.toggle('is-overridden', Math.abs(Number(number.value) - base) > 1e-9);
    });
  }

  function updatePresetDesc(kind) {
    const select = $(`[data-weight-preset="${kind}"]`);
    const desc = $(`[data-preset-desc="${kind}"]`);
    if (!select || !desc) return;
    const info = WEIGHT_PRESET_INFO[select.value] || WEIGHT_PRESET_INFO.custom;
    desc.textContent = info.desc;
  }

  function syncWeightPresetFromInputs(kind) {
    const select = $(`[data-weight-preset="${kind}"]`);
    if (!select) return;
    const defaults = (currentAdvancedDefaults[kind] || {}).weights || {};
    if (!Object.keys(defaults).length) return;
    const weights = readWeightValues(kind);
    select.value = detectWeightPreset(kind, weights, defaults);
    updatePresetDesc(kind);
    updateWeightOverrideStyles(kind, defaults);
  }

  function applyPresetWeights(kind, mode) {
    const defaults = (currentAdvancedDefaults[kind] || {}).weights || {};
    const weights = computePresetWeights(kind, mode, defaults);
    Object.entries(weights).forEach(([key, value]) => {
      const number = $(`[data-adv-path="${kind}.weights.${key}"]`);
      const range = $(`[data-weight-range="${kind}.weights.${key}"]`);
      if (number) number.value = value;
      if (range) range.value = value;
    });
    const select = $(`[data-weight-preset="${kind}"]`);
    if (select) select.value = mode;
    updatePresetDesc(kind);
    updateWeightOverrideStyles(kind, defaults);
  }

  function renderWeightPresetBox(kind, weights, defaults) {
    const current = detectWeightPreset(kind, weights, defaults);
    const options = ['default', 'strict', 'loose', 'custom']
      .map(
        (mode) =>
          `<option value="${mode}" ${mode === current ? 'selected' : ''}>${WEIGHT_PRESET_INFO[mode].label}</option>`,
      )
      .join('');
    const positive = kind === 'jav' ? JAV_WEIGHT_POSITIVE : CAT3_WEIGHT_POSITIVE;
    const negative = kind === 'jav' ? JAV_WEIGHT_NEGATIVE : CAT3_WEIGHT_NEGATIVE;
    return `<div class="weight-preset-box">
      <div class="weight-preset-row">
        <label class="field" for="weight-preset-${attr(kind)}">
          <span>权重预设</span>
          <select id="weight-preset-${attr(kind)}" data-weight-preset="${attr(kind)}">${options}</select>
        </label>
        <p class="preset-desc" data-preset-desc="${attr(kind)}">${escapeHtml(WEIGHT_PRESET_INFO[current].desc)}</p>
      </div>
      <details class="weight-details">
        <summary>展开详细权重设置（高级微调） <small>默认隐藏；用于逐项调整证据权重</small></summary>
        <div class="weight-details-body">
          ${renderWeightSection(kind, weights, defaults, positive, negative)}
        </div>
      </details>
    </div>`;
  }

  function renderAdvText(label, path, value, options) {
    const opts = options || {};
    const help = opts.help ? `<small>${escapeHtml(opts.help)}</small>` : '';
    const isNumber = opts.type === 'number';
    const numberAttrs = isNumber
      ? `inputmode="decimal" step="${opts.step !== undefined ? attr(opts.step) : 'any'}" ${opts.min !== undefined ? `min="${attr(opts.min)}"` : ''} ${opts.max !== undefined ? `max="${attr(opts.max)}"` : ''}`
      : '';
    return `<label class="field ${opts.full ? 'field-full' : ''}">
      <span>${escapeHtml(label)}</span>
      <input type="${isNumber ? 'number' : 'text'}" ${numberAttrs} autocomplete="off" spellcheck="false" data-adv-path="${attr(path)}" data-adv-type="${isNumber ? (opts.integer ? 'int' : 'float') : 'text'}" value="${attr(value === undefined || value === null ? '' : value)}">
      ${help}
    </label>`;
  }

  function renderAdvTextarea(label, path, value, options) {
    const opts = options || {};
    const rows = opts.rows || 4;
    const help = opts.help ? `<small>${escapeHtml(opts.help)}</small>` : '';
    const mono = opts.mono === false ? '' : ' mono';
    return `<label class="field ${opts.full !== false ? 'field-full' : ''}">
      <span>${escapeHtml(label)}</span>
      <textarea rows="${rows}" class="${mono.trim()}" spellcheck="false" data-adv-path="${attr(path)}" data-adv-type="${opts.type || 'list'}">${escapeHtml(value || '')}</textarea>
      ${help}
    </label>`;
  }

  function renderAdvList(label, path, values, options) {
    const opts = options || {};
    return renderAdvTextarea(label, path, (values || []).join('\n'), {
      rows: opts.rows || 4,
      help: opts.help,
      type: 'list',
      full: opts.full,
    });
  }

  function renderAdvRanges(label, path, ranges, options) {
    const opts = options || {};
    const text = (ranges || []).map((pair) => `${pair[0]}-${pair[1]}`).join('\n');
    return renderAdvTextarea(label, path, text, {
      rows: opts.rows || 3,
      help: opts.help,
      type: 'ranges',
      full: opts.full,
    });
  }

  function renderAdvWeights(group, weights, defaults, entries) {
    const current = weights || {};
    const base = defaults || {};
    return `<div class="weights-grid">${entries
      .map(([key, label, help]) => {
        const value = current[key] !== undefined ? Number(current[key]) : 0;
        const defaultValue = base[key] !== undefined ? Number(base[key]) : value;
        const changed = Math.abs(value - defaultValue) > 1e-9;
        const inputId = `weight-${group}-${key}`;
        return `<div class="weight-item${changed ? ' is-overridden' : ''}">
          <div class="weight-head">
            <label for="${attr(inputId)}">${escapeHtml(label)}</label>
            <span class="weight-default">默认 ${escapeHtml(defaultValue)}</span>
          </div>
          <div class="weight-control">
            <input type="range" min="0" max="1" step="0.01" value="${attr(value)}" data-weight-range="${attr(group)}.weights.${attr(key)}" aria-label="${attr(label)} 权重滑块">
            <input id="${attr(inputId)}" type="number" inputmode="decimal" step="0.01" min="0" max="1" data-adv-path="${attr(group)}.weights.${attr(key)}" data-adv-type="float" value="${attr(value)}">
          </div>
          <small>${escapeHtml(help)}</small>
        </div>`;
      })
      .join('')}</div>`;
  }

  function renderWeightSection(group, weights, defaults, positive, negative) {
    return `<div class="weight-section">
      <h4>加分项 <small>命中对应证据时增加置信度</small></h4>
      ${renderAdvWeights(group, weights, defaults, positive)}
      <h4>扣分项 <small>出现异常证据时减少置信度</small></h4>
      ${renderAdvWeights(group, weights, defaults, negative)}
    </div>`;
  }

  function collectRuntimeSettings(root) {
    const values = {};
    $$('[data-config-key]', root).forEach((input) => {
      const key = input.dataset.configKey;
      const type = input.dataset.configType;
      if (type === 'bool') {
        values[key] = input.checked;
      } else if (type === 'int') {
        const number = Number(input.value);
        if (input.value.trim() === '' || !Number.isInteger(number)) {
          throw new Error(`${key} 必须是整数`);
        }
        values[key] = number;
      } else if (type === 'float') {
        const number = Number(input.value);
        if (input.value.trim() === '' || Number.isNaN(number)) {
          throw new Error(`${key} 必须是数字`);
        }
        values[key] = number;
      } else if (type === 'list') {
        values[key] = input.value
          .split(/\r?\n|,/)
          .map((entry) => entry.trim())
          .filter(Boolean);
      }
    });
    return values;
  }

  function collectAdvancedRules(root) {
    const result = { naming: {}, jav: { weights: {} }, cat3: { weights: {} }, scan: {} };
    $$('[data-adv-path]', root).forEach((input) => {
      const parts = input.dataset.advPath.split('.');
      const type = input.dataset.advType;
      let value;
      if (type === 'list') {
        value = input.value
          .split(/\r?\n|,/)
          .map((entry) => entry.trim())
          .filter(Boolean);
      } else if (type === 'ranges') {
        value = input.value
          .split(/\r?\n/)
          .map((line) => line.trim())
          .filter(Boolean)
          .map((line) => {
            const match = line.match(/^(\d+)\s*[-~,]\s*(\d+)$/);
            if (!match) {
              throw new Error(`号段格式错误: ${line}（应为 最小-最大）`);
            }
            const low = Number(match[1]);
            const high = Number(match[2]);
            if (low > high) {
              throw new Error(`号段最小值不能大于最大值: ${line}`);
            }
            return [low, high];
          });
      } else if (type === 'int') {
        const number = Number(input.value);
        if (input.value.trim() === '' || !Number.isInteger(number)) {
          throw new Error(`${input.dataset.advPath} 必须是整数`);
        }
        value = number;
      } else if (type === 'float') {
        const number = Number(input.value);
        if (input.value.trim() === '' || Number.isNaN(number)) {
          throw new Error(`${input.dataset.advPath} 必须是数字`);
        }
        value = number;
      } else {
        value = input.value.trim();
      }
      if (parts.length === 3) {
        const [section, sub, key] = parts;
        result[section][sub][key] = value;
      } else {
        const [section, key] = parts;
        result[section][key] = value;
      }
    });
    return result;
  }

  function activateSettingsTab(tab, updateHistory) {
    if (!SETTINGS_TABS.some(([value]) => value === tab)) tab = 'general';
    state.settingsTab = tab;
    $$('[data-settings-tab]').forEach((button) => {
      const active = button.dataset.settingsTab === tab;
      button.classList.toggle('is-active', active);
      button.setAttribute('aria-selected', active ? 'true' : 'false');
    });
    $$('[data-settings-pane]').forEach((pane) => {
      pane.hidden = pane.dataset.settingsPane !== tab;
    });
    if (updateHistory) updateHistoryForFilter('settings');
  }

  async function loadSettings() {
    const container = byId('view-settings');
    showLoading(container, '正在加载设置…');
    try {
      const data = await api('/api/settings');
      updateDryRunPill(Boolean(data.dry_run));
      const dryRun = Boolean(data.dry_run);
      const writable = Boolean(data.download_writable);
      const minLength = Number(data.min_password_length || 8);
      const usernameRule = data.username_rule || '用户名需为 3-32 位字母、数字、下划线、点或连字符';
      const configItems = Array.isArray(data.config_items) ? data.config_items : [];
      const pathsInfo = Array.isArray(data.paths) ? data.paths : [];
      const rulesInfo = data.rules_info || {};
      const tmdbInfo = data.tmdb || {};
      currentTmdbEnabled = Boolean(tmdbInfo.enabled);
      const tmdbTokenPlaceholder = tmdbInfo.access_token_configured
        ? '已配置（留空保持不变）'
        : '粘贴 TMDB Access Token（v4）';
      const tmdbKeyPlaceholder = tmdbInfo.api_key_configured
        ? '已配置（留空保持不变）'
        : '粘贴 TMDB API Key（v3）';
      const tmdbLanguageValues = ['zh-CN', 'zh-TW', 'en-US', 'ja-JP', 'ko-KR'];
      if (tmdbInfo.language && !tmdbLanguageValues.includes(tmdbInfo.language)) {
        tmdbLanguageValues.unshift(tmdbInfo.language);
      }
      const tmdbLanguageLabels = {
        'zh-CN': '简体中文',
        'zh-TW': '繁體中文',
        'en-US': 'English',
        'ja-JP': '日本語',
        'ko-KR': '한국어',
      };
      const tmdbLanguageOptions = tmdbLanguageValues
        .map(
          (lang) =>
            `<option value="${attr(lang)}" ${lang === tmdbInfo.language ? 'selected' : ''}>${escapeHtml(lang)}${tmdbLanguageLabels[lang] ? `（${tmdbLanguageLabels[lang]}）` : ''}</option>`,
        )
        .join('');
      const configMap = {};
      configItems.forEach((item) => { configMap[item.key] = item; });
      const field = (key, extraClass) => (configMap[key] ? renderConfigSetting(configMap[key], extraClass) : '');
      const advancedRules = data.advanced_rules || {};
      const advancedDefaults = data.advanced_defaults || {};
      currentAdvancedDefaults = advancedDefaults;
      const activeTab = SETTINGS_TABS.some(([value]) => value === state.settingsTab)
        ? state.settingsTab
        : 'general';
      const modeBadge = badge(dryRun ? 'Dry Run 演练' : '正式运行', dryRun ? 'info' : 'success');
      const toggleLabel = dryRun ? '切换为正式运行' : '切回 Dry Run 演练';
      const toggleClass = dryRun ? 'btn btn-primary' : 'btn btn-outline';
      const toggleDisabled = dryRun && !writable ? 'disabled' : '';

      const featureToggle = (key, label) => {
        const item = configMap[key];
        if (!item) return '';
        const id = `config-${key}`;
        const override = item.override ? badge('已覆盖', 'warning') : '';
        return `<label class="feature-toggle" for="${attr(id)}">
          <span class="feature-toggle-text"><strong>${escapeHtml(label)}</strong> ${override}</span>
          <input id="${attr(id)}" type="checkbox" data-config-key="${attr(key)}" data-config-type="bool" data-feature-toggle="${attr(key.replace('_enabled', ''))}" ${item.value ? 'checked' : ''}>
        </label>`;
      };

      const adv = advancedRules;
      const defaults = advancedDefaults;
      const naming = adv.naming || {};
      const jav = adv.jav || {};
      const cat3 = adv.cat3 || {};
      const scanRules = adv.scan || {};
      const javDefaults = defaults.jav || {};
      const cat3Defaults = defaults.cat3 || {};

      const commonRecognitionHtml = `
        <div class="card panel settings-section" data-default-collapsed="1">
          <div class="section-head">
            <div>
              <h2>通用识别规则</h2>
              <p class="hint">自动归档阈值与两类媒体共用的文件过滤；与下方 JAV / CAT3 规则一起预览应用。</p>
            </div>
            <button class="btn btn-outline btn-sm" type="button" data-reset-group="common">恢复本组默认</button>
          </div>
          <div class="form-grid two">
            ${field('auto_archive_threshold')}
            ${field('video_extensions')}
          </div>
          <div class="form-grid single" style="margin-top:14px">
            ${field('ignore_extensions')}
          </div>
        </div>`;

      const javBodyHtml = `
        <div class="feature-subhead">
          <h3>番号匹配</h3>
          <p class="hint">正则匹配出候选番号后，再经过标签过滤、号段排除和域名惩罚。</p>
        </div>
        ${renderAdvTextarea('番号正则', 'jav.pattern', jav.pattern, { rows: 3, type: 'text', help: '必须包含命名分组 (?P<label>...) (?P<sep>...) (?P<number>...) (?P<marker>...)；编译时忽略大小写' })}
        <div class="form-grid three" style="margin-top:14px">
          ${renderAdvList('后缀标记', 'jav.suffix_markers', jav.suffix_markers, { help: '如 UC / CH / C / U，每行一个' })}
          ${renderAdvList('排除标签', 'jav.exclude_labels', jav.exclude_labels, { help: '这些字母组合不当作番号，每行一个' })}
          ${renderAdvList('域名后缀', 'jav.domain_suffixes', jav.domain_suffixes, { help: '候选番号后紧跟这些域名后缀时重罚' })}
        </div>
        <div class="form-grid two" style="margin-top:14px">
          ${renderAdvRanges('排除号段', 'jav.reject_number_ranges', jav.reject_number_ranges, { help: '每行 "最小-最大"，如 1900-2099，避免把年份当番号' })}
          <div></div>
        </div>
        <div class="weight-section-head">
          <h3 class="subhead">置信度权重</h3>
          <p class="form-hint">JAV 置信度 = 基础分 + 分隔符加分 + 数字位数加分 + 后缀标记加分 − 短标签/域名扣分（结果限制在 0～1）。默认使用预设权重即可；需要微调时再展开详细权重，并用「预览并应用」验证。</p>
        </div>
        ${renderWeightPresetBox('jav', jav.weights, javDefaults.weights)}`;

      const cat3BodyHtml = `
        <div class="feature-subhead">
          <h3>命名模板</h3>
          <p class="hint">目录名与视频基名使用同一模板结果，视频扩展名自动保留。</p>
        </div>
        <div class="form-grid two">
          ${renderAdvText('中文命名模板', 'naming.cat3_chinese', naming.cat3_chinese, { help: '可用占位符：{title} 片名、{year} 年份（两者都必须出现）。示例：{title} ({year})、{title} [{year}]、{year} - {title}' })}
          ${renderAdvText('英文命名模板', 'naming.cat3_english', naming.cat3_english, { help: '可用占位符同上；仅在无中文片名时使用。示例：{title} ({year})、{title} [{year}]' })}
        </div>
        <p class="form-hint">当前仅支持 <code>{title}</code> 与 <code>{year}</code> 两个占位符；默认中英文模板均为 <code>{title} ({year})</code>。</p>

        <div class="feature-subhead" style="margin-top:18px">
          <h3>标题与年份提取</h3>
          <p class="hint">年份是识别边界：年份前提取片名，年份后已知标签清理、未知后缀按噪声宽容忽略；片名中的续集数字（如 3）会保留。</p>
        </div>
        <div class="form-grid two">
          ${renderAdvText('年份下限', 'cat3.year_min', cat3.year_min, { type: 'number', integer: true, min: 1000, max: 9999, help: '允许识别的最早年份' })}
          ${renderAdvText('年份上限', 'cat3.year_max', cat3.year_max, { type: 'number', integer: true, min: 1000, max: 9999, help: '允许识别的最晚年份' })}
        </div>

        <div class="feature-subhead" style="margin-top:18px">
          <h3>噪声/标签词</h3>
          <p class="hint">内置常见画质/字幕/语言/版本标签已自动处理，无需维护多个词表；这里只需补充额外遇到的站点名、特供版、特殊后缀等噪声词。</p>
        </div>
        <div class="form-grid single">
          ${field('cat3_noise_words')}
        </div>

        <div class="weight-section-head">
          <h3 class="subhead">置信度权重</h3>
          <p class="form-hint">CAT3 置信度 = 命中证据加分 − 异常证据扣分（结果限制在 0～1）；达到「自动归档置信度阈值」且无未解决告警才会自动归档，否则进入人工审核。默认使用预设权重即可；需要微调时再展开详细权重。</p>
        </div>
        ${renderWeightPresetBox('cat3', cat3.weights, cat3Defaults.weights)}`;

      const scanBodyHtml = `
        <div class="form-grid two">
          ${field('ffprobe_timeout_seconds')}
          ${renderAdvText('FFprobe 可执行文件', 'scan.ffprobe_executable', scanRules.ffprobe_executable, { help: '默认 ffprobe（镜像内已安装）；也可填绝对路径' })}
        </div>
        <div class="form-grid three" style="margin-top:14px">
          ${renderAdvList('字幕扩展名', 'scan.subtitle_extensions', scanRules.subtitle_extensions, { help: '保留为伴随字幕文件' })}
          ${renderAdvList('图片扩展名', 'scan.image_extensions', scanRules.image_extensions, { help: '封面/图片伴随文件' })}
          ${renderAdvList('NFO 扩展名', 'scan.nfo_extensions', scanRules.nfo_extensions, { help: '媒体信息文件' })}
        </div>
        <div class="form-grid single" style="margin-top:14px">
          ${field('ignore_directories')}
        </div>`;

      container.innerHTML = `
        <div class="settings-tabs" role="tablist" aria-label="设置分类">
          ${SETTINGS_TABS.map(
            ([value, label]) => `<button type="button" role="tab" class="settings-tab ${value === activeTab ? 'is-active' : ''}" data-settings-tab="${value}" aria-selected="${value === activeTab}">${escapeHtml(label)}</button>`,
          ).join('')}
        </div>
        <div class="settings-panes">
          <section class="settings-pane" data-settings-pane="general" ${activeTab === 'general' ? '' : 'hidden'}>
            <div class="card panel settings-section">
              <div class="section-head">
                <div>
                  <h2>运行模式</h2>
                  <p class="hint">控制归档引擎是仅演练，还是真实移动/重命名媒体文件。</p>
                </div>
                ${modeBadge}
              </div>
              <div class="mode-banner">
                ${dryRun
                  ? '当前为 <strong>Dry Run 演练</strong>：只生成目标路径与 SHA-256 计划，不移动任何文件。'
                  : '当前为 <strong>正式运行</strong>：新分类通过的条目（以及已有 DRY_RUN 条目）会真实归档移动。'}
              </div>
              <div class="settings-inline">
                <p class="settings-desc">
                  ${dryRun
                    ? '切换后会立即唤醒后台扫描线程，已有 DRY_RUN 条目也会在安全检查通过后开始真实归档。建议切换前先备份 appdata 与数据库。'
                    : '如需回到只演练不移动文件的状态，可随时切回 Dry Run；已归档的条目不会被回滚。'}
                </p>
                <div class="settings-actions" style="margin-top:0">
                  <button id="toggle-mode-btn" class="${toggleClass}" type="button" ${toggleDisabled}>${escapeHtml(toggleLabel)}</button>
                </div>
              </div>
              ${!writable ? `<p class="form-error">下载目录当前不可写（${escapeHtml(data.download_path)}），无法切换为正式运行。请确认 .env 的 DOWNLOADS_MODE=rw 且目录已挂载，再重建容器。</p>` : ''}
            </div>

            <div class="card panel settings-section">
              <div class="section-head">
                <div>
                  <h2>扫描调度与过滤</h2>
                  <p class="hint">控制后台轮询周期、文件稳定等待时间与隐藏项过滤，保存后下一周期立即生效；FFprobe 设置位于「识别与规则 → 探测与伴随文件」。</p>
                </div>
              </div>
              <div class="form-grid three">
                ${field('scan_interval_seconds')}
                ${field('scan_stable_seconds')}
                ${field('ignore_hidden')}
              </div>
            </div>

            <p class="form-error runtime-error" role="alert" hidden></p>
            <div class="settings-pane-actions">
              <button class="btn btn-outline btn-sm" type="button" data-runtime-reset>恢复默认</button>
              <button class="btn btn-primary btn-sm" type="button" data-runtime-save>保存参数</button>
            </div>
          </section>

          <section class="settings-pane" data-settings-pane="recognition" ${activeTab === 'recognition' ? '' : 'hidden'}>
            <div class="card panel settings-section quick-test-card">
              <div class="section-head">
                <div>
                  <h2>快速测试文件名</h2>
                  <p class="hint">输入后约 0.4 秒自动在线测试（配置 TMDB 时会联网匹配并显示查询状态）；也可点击在线测试按钮或按 Enter 立即测试。仅本地草稿预览，不保存设置。</p>
                </div>
              </div>
              <div class="quick-test-row">
                <input id="quick-test-name" class="mono" type="text" spellcheck="false" autocomplete="off" placeholder="例如 [戏梦巴黎].The.Dreamers.2003.UNCUT.BluRay.720p.x264.AC3-CMCT.mkv">
                <button id="quick-test-btn" class="btn btn-primary btn-sm" type="button">${currentTmdbEnabled ? '在线测试' : '测试识别'}</button>
              </div>
              <p id="quick-test-status" class="quick-test-status" aria-live="polite" aria-hidden="true"></p>
              <div id="quick-test-result" class="quick-test-result" hidden></div>
            </div>

            <div class="card panel settings-section" id="tmdb-settings-card" data-default-collapsed="1">
              <div class="section-head">
                <div>
                  <h2>TMDB 元数据辅助</h2>
                  <p class="hint">凭据、语言、超时、缓存与启停全部在 WebUI 管理并保存在本地 SQLite，保存后立即用于扫描/在线预览，无需重启或修改 .env。可用「测试凭据」验证输入框中的新凭据（留空则测试当前已配置凭据）。</p>
                </div>
                <div class="feature-head-actions">
                  ${badge(tmdbInfo.enabled ? '已启用' : (tmdbInfo.configured ? '已配置但未启用' : '未配置'), tmdbInfo.enabled ? 'success' : 'neutral')}
                  ${tmdbInfo.source === 'web' ? badge('WebUI 凭据', 'info') : tmdbInfo.source === 'env' ? badge('.env 凭据', 'neutral') : ''}
                </div>
              </div>
              <div class="form-grid two">
                <label class="field" for="tmdb-access-token">
                  <span>TMDB Access Token（v4，优先）</span>
                  <input id="tmdb-access-token" type="password" autocomplete="new-password" spellcheck="false" placeholder="${attr(tmdbTokenPlaceholder)}">
                  <small>${tmdbInfo.access_token_configured ? '当前已配置（不会回显）；留空保持不变' : '当前未配置'}</small>
                </label>
                <label class="field" for="tmdb-api-key">
                  <span>TMDB API Key（v3，备选）</span>
                  <input id="tmdb-api-key" type="password" autocomplete="new-password" spellcheck="false" placeholder="${attr(tmdbKeyPlaceholder)}">
                  <small>${tmdbInfo.api_key_configured ? '当前已配置（不会回显）；留空保持不变' : '当前未配置'}</small>
                </label>
              </div>
              <div class="form-grid three" style="margin-top:14px">
                <label class="field" for="tmdb-language">
                  <span>TMDB 匹配语言</span>
                  <select id="tmdb-language">${tmdbLanguageOptions}</select>
                  <small>中文候选使用此语言；纯英文候选固定使用 en-US 查询</small>
                </label>
                <label class="field" for="tmdb-timeout-seconds">
                  <span>请求超时（秒）</span>
                  <input id="tmdb-timeout-seconds" type="number" min="1" max="60" step="1" value="${attr(tmdbInfo.timeout_seconds ?? 10)}">
                  <small>TMDB 单次请求超时，1–60 秒</small>
                </label>
                <label class="field" for="tmdb-cache-days">
                  <span>结果缓存（天）</span>
                  <input id="tmdb-cache-days" type="number" min="0" max="3650" step="1" value="${attr(tmdbInfo.cache_days ?? 30)}">
                  <small>SQLite 缓存天数，0 表示不缓存</small>
                </label>
              </div>
              <label class="feature-toggle tmdb-enabled-toggle" for="tmdb-enabled">
                <span class="feature-toggle-text">
                  <strong>启用 TMDB 元数据辅助</strong>
                  <small>关闭后不进行在线匹配；已保存的凭据与参数保留，可随时重新开启</small>
                </span>
                <input id="tmdb-enabled" type="checkbox" ${tmdbInfo.enabled_preference !== false ? 'checked' : ''}>
              </label>
              <p class="form-hint">两种凭据至少填写一种即可；所有 TMDB 设置（凭据、语言、超时、缓存、启停）都保存在本地 SQLite（runtime_settings），不会在日志或接口中回显。清除凭据后 TMDB 将停用，重新填写并保存即可恢复。</p>
              <p id="tmdb-settings-error" class="form-error" role="alert" hidden></p>
              <p id="tmdb-test-result" class="form-hint tmdb-test-result" role="status" aria-live="polite" hidden></p>
              <div class="settings-pane-actions" style="justify-content:flex-start">
                <button id="tmdb-test-btn" class="btn btn-outline btn-sm" type="button">测试凭据</button>
                <button id="tmdb-clear-btn" class="btn btn-outline btn-sm" type="button" ${tmdbInfo.web_access_token_configured || tmdbInfo.web_api_key_configured ? '' : 'disabled'}>清除 WebUI 凭据</button>
                <button id="tmdb-save-btn" class="btn btn-primary btn-sm" type="button">保存 TMDB 设置</button>
              </div>
            </div>

            ${commonRecognitionHtml}
            <div class="feature-off-note" id="dual-disabled-warning" hidden>JAV 识别与 CAT3 识别均已关闭：所有媒体条目都会进入人工审核，不会自动识别与归档。</div>

            <div class="card panel settings-section feature-card" data-feature-card="jav" data-default-collapsed="1">
              <div class="section-head feature-head">
                <div>
                  <h2>JAV 识别</h2>
                  <p class="hint">番号正则、附加标记、排除标签、域名后缀、排除号段与置信度权重。</p>
                </div>
                <div class="feature-head-actions">
                  <button class="btn btn-outline btn-sm" type="button" data-reset-group="jav">恢复本组默认</button>
                  ${featureToggle('jav_enabled', '启用 JAV 识别')}
                </div>
              </div>
              <div class="feature-off-note" data-feature-off="jav" hidden>已关闭 JAV 识别：以下 JAV 规则将不参与识别，关闭期间文件名命中番号也不会被自动归类为 JAV。</div>
              <div class="feature-body" data-feature-body="jav">
                ${javBodyHtml}
              </div>
            </div>

            <div class="card panel settings-section feature-card" data-feature-card="cat3" data-default-collapsed="1">
              <div class="section-head feature-head">
                <div>
                  <h2>CAT3 识别</h2>
                  <p class="hint">命名模板、标题与年份提取、发行语言标签与置信度权重。</p>
                </div>
                <div class="feature-head-actions">
                  <button class="btn btn-outline btn-sm" type="button" data-reset-group="cat3">恢复本组默认</button>
                  ${featureToggle('cat3_enabled', '启用 CAT3 识别')}
                </div>
              </div>
              <div class="feature-off-note" data-feature-off="cat3" hidden>已关闭 CAT3 识别：以下 CAT3 规则与命名模板将不参与识别，关闭期间命中片名/年份也不会被自动归类为 CAT3。</div>
              <div class="feature-body" data-feature-body="cat3">
                ${cat3BodyHtml}
              </div>
            </div>

            <div class="card panel settings-section" data-default-collapsed="1">
              <div class="section-head">
                <div>
                  <h2>探测与伴随文件</h2>
                  <p class="hint">FFprobe 探测配置与字幕 / 图片 / NFO 等伴随文件扩展名。</p>
                </div>
                <button class="btn btn-outline btn-sm" type="button" data-reset-group="probe">恢复本组默认</button>
              </div>
              ${scanBodyHtml}
            </div>

            <p class="form-hint">各规则卡片默认收起以保持页面清晰，展开/收起状态会自动记住；通用识别规则、JAV 识别、CAT3 识别、探测与伴随文件会一起进入预览，确认前不会写入运行时设置。</p>
            <p class="form-error runtime-error" role="alert" hidden></p>
            <div class="settings-pane-actions">
              <button class="btn btn-outline btn-sm" type="button" data-recognition-reset-all>恢复全部默认</button>
              <button class="btn btn-primary btn-sm" type="button" data-recognition-preview>预览并应用</button>
            </div>
          </section>

          <section class="settings-pane" data-settings-pane="account" ${activeTab === 'account' ? '' : 'hidden'}>
            <div class="settings-columns two">
              <div class="card panel settings-section">
                <div class="section-head">
                  <div>
                    <h2>修改用户名</h2>
                    <p class="hint">旧用户名立即失效，其他已登录会话需重新登录。</p>
                  </div>
                  ${badge(data.username || state.user || 'admin', 'neutral')}
                </div>
                <form id="username-form" class="settings-form" novalidate>
                  <label class="field" for="username-new"><span>新用户名</span>
                    <input id="username-new" autocomplete="username" required placeholder="例如 fishme_admin">
                    <small>${escapeHtml(usernameRule)}</small>
                  </label>
                  <label class="field" for="username-password"><span>当前密码（验证身份）</span>
                    <input id="username-password" type="password" autocomplete="current-password" required>
                  </label>
                  <p id="username-error" class="form-error" role="alert" hidden></p>
                  <div class="settings-actions">
                    <button id="username-submit" class="btn btn-primary" type="submit">更新用户名</button>
                  </div>
                  <p class="form-hint">当前用户名：${escapeHtml(data.username || '')}；修改成功后当前页自动换发新会话，下次登录请使用新用户名。</p>
                </form>
              </div>

              <div class="card panel settings-section">
                <div class="section-head">
                  <div>
                    <h2>修改登录密码</h2>
                    <p class="hint">校验当前密码，至少 ${minLength} 位；成功后其他会话失效。</p>
                  </div>
                  ${badge(data.username || state.user || 'admin', 'neutral')}
                </div>
                <form id="password-form" class="settings-form" novalidate>
                  <label class="field" for="pw-current"><span>当前密码</span>
                    <input id="pw-current" type="password" autocomplete="current-password" required>
                  </label>
                  <label class="field" for="pw-new"><span>新密码</span>
                    <input id="pw-new" type="password" autocomplete="new-password" minlength="${minLength}" required placeholder="至少 ${minLength} 个字符">
                  </label>
                  <label class="field" for="pw-confirm"><span>确认新密码</span>
                    <input id="pw-confirm" type="password" autocomplete="new-password" required>
                  </label>
                  <p id="password-error" class="form-error" role="alert" hidden></p>
                  <div class="settings-actions">
                    <button id="password-submit" class="btn btn-primary" type="submit">更新密码</button>
                  </div>
                  <p class="form-hint">密码使用 PBKDF2 哈希保存在 SQLite 中；修改成功后其他已登录设备会被要求重新登录。</p>
                </form>
              </div>
            </div>
          </section>

          <section class="settings-pane" data-settings-pane="system" ${activeTab === 'system' ? '' : 'hidden'}>
            <div class="card panel settings-section">
              <div class="section-head">
                <div>
                  <h2>目录（只读）</h2>
                  <p class="hint">以下为容器内挂载路径；宿主机路径由 .env 控制，修改后需重建容器。</p>
                </div>
              </div>
              <div class="path-list">
                ${pathsInfo
                  .map(
                    (entry) => `<div class="path-row">
                      <div class="path-label"><strong>${escapeHtml(entry.label || '')}</strong><small>${escapeHtml(entry.env_var || '')}</small></div>
                      <div class="path-value"><code>${escapeHtml(entry.container || '')}</code></div>
                      <div class="path-status">${badge(entry.writable ? '可写' : '只读', entry.writable ? 'success' : 'warning')}</div>
                    </div>`,
                  )
                  .join('')}
              </div>
            </div>

            <div class="card panel settings-section">
              <div class="section-head">
                <div>
                  <h2>rules.yaml 与高级规则说明</h2>
                  <p class="hint">WebUI 保存的识别与高级规则以运行时覆盖存储于 SQLite，优先级高于 rules.yaml；恢复默认即回到文件默认值。</p>
                </div>
              </div>
              <div class="review-reason">${escapeHtml(rulesInfo.note || '')}</div>
              <div class="path-list" style="margin-top:12px">
                <div class="path-row">
                  <div class="path-label"><strong>容器内规则文件</strong><small>基础默认（只读挂载）</small></div>
                  <div class="path-value"><code>${escapeHtml(rulesInfo.container_file || '/app/config/rules.yaml')}</code></div>
                  <div class="path-status">${badge('文件默认', 'neutral')}</div>
                </div>
                <div class="path-row">
                  <div class="path-label"><strong>宿主机规则文件</strong><small>appdata，修改后需重启</small></div>
                  <div class="path-value"><code>${escapeHtml(rulesInfo.host_file || '')}</code></div>
                  <div class="path-status">${badge('基础默认', 'neutral')}</div>
                </div>
              </div>
              <div class="review-reason" style="margin-top:12px">
                <strong>TMDB 元数据辅助：</strong>
                ${badge(tmdbInfo.enabled ? '已启用' : (tmdbInfo.configured ? '已配置但未启用' : '未配置'), tmdbInfo.enabled ? 'success' : 'neutral')}
                ${tmdbInfo.enabled
                  ? `当前来源：${tmdbInfo.source === 'web' ? 'WebUI 保存的凭据' : '.env 环境变量'}；匹配语言 ${escapeHtml(tmdbInfo.language || 'zh-CN')}；仅在需要时辅助 CAT3 标题/年份识别，结果会缓存。`
                  : '请在「识别与规则 → TMDB 元数据辅助」中填写凭据与参数（访问令牌/API Key、语言、超时、缓存、启停），保存后即时生效。'}
              </div>
            </div>
          </section>
        </div>
      `;

      enhanceCollapsibleSections(container);
      enhancePasswordInputs(container);
      $$('[data-settings-tab]', container).forEach((button) => {
        button.addEventListener('click', () => activateSettingsTab(button.dataset.settingsTab, true));
      });

      const toggleButton = byId('toggle-mode-btn');
      if (toggleButton) {
        toggleButton.addEventListener('click', async () => {
          const targetDryRun = !dryRun;
          const confirmText = targetDryRun
            ? '确认切回 Dry Run 演练模式？新分类条目将只生成计划，不再移动文件。'
            : '确认切换为正式运行？后台会在安全检查通过后真实移动/重命名媒体文件，此操作不可自动撤销。\n\n建议先确认 Dry Run 结果并备份数据库。';
          if (!window.confirm(confirmText)) return;
          toggleButton.disabled = true;
          toggleButton.textContent = '切换中…';
          try {
            await api('/api/settings/dry-run', {
              method: 'POST',
              body: { dry_run: targetDryRun },
            });
            toast(targetDryRun ? '已切回 Dry Run 演练模式' : '已切换为正式运行，后台将开始处理', 'success');
            await refreshOverviewQuiet();
            await loadSettings();
          } catch (err) {
            if (err.status !== 401) toast(err.message || '切换失败', 'error');
            toggleButton.disabled = false;
            toggleButton.textContent = toggleLabel;
          }
        });
      }

      const runtimeSaveButtons = $$('[data-runtime-save]', container);
      const runtimeResetButtons = $$('[data-runtime-reset]', container);
      const resetAllButtons = $$('[data-recognition-reset-all]', container);
      const previewButtons = $$('[data-recognition-preview]', container);
      const runtimeErrorNodes = $$('.runtime-error', container);
      const setRuntimeError = (message) => {
        runtimeErrorNodes.forEach((node) => {
          node.textContent = message || '';
          node.hidden = !message;
        });
      };
      const setRuntimeBusy = (busy) => {
        runtimeSaveButtons.forEach((button) => {
          button.disabled = busy;
          button.textContent = busy ? '保存中…' : '保存参数';
        });
        runtimeResetButtons.forEach((button) => { button.disabled = busy; });
        resetAllButtons.forEach((button) => { button.disabled = busy; });
        previewButtons.forEach((button) => { button.disabled = busy; });
      };

      runtimeSaveButtons.forEach((button) => {
        button.addEventListener('click', async () => {
          setRuntimeError('');
          let values = {};
          try {
            values = collectRuntimeSettings($('[data-settings-pane="general"]', container));
          } catch (err) {
            setRuntimeError(err.message);
            return;
          }
          setRuntimeBusy(true);
          try {
            await api('/api/settings/runtime', { method: 'POST', body: { settings: values } });
            toast('扫描参数已保存，后台将在下一周期生效', 'success');
            await refreshOverviewQuiet();
            await loadSettings();
          } catch (err) {
            if (err.status !== 401) setRuntimeError(err.message || '保存失败');
            setRuntimeBusy(false);
          }
        });
      });

      runtimeResetButtons.forEach((button) => {
        button.addEventListener('click', async () => {
          if (!window.confirm('确认恢复所有扫描与基础识别参数为默认值？（不影响高级规则与账号）')) return;
          setRuntimeBusy(true);
          try {
            await api('/api/settings/runtime/reset', { method: 'POST' });
            toast('已恢复基础默认参数', 'success');
            await loadSettings();
          } catch (err) {
            if (err.status !== 401) toast(err.message || '恢复失败', 'error');
            setRuntimeBusy(false);
          }
        });
      });

      resetAllButtons.forEach((button) => {
        button.addEventListener('click', async () => {
          if (!window.confirm('确认恢复所有识别与规则设置为默认值？（包含通用规则、JAV/CAT3 规则与探测伴随文件；不影响运行模式和账号）')) return;
          setRuntimeBusy(true);
          try {
            await api('/api/settings/runtime/reset', { method: 'POST' });
            await api('/api/settings/advanced/reset', { method: 'POST' });
            toast('已恢复全部识别与规则默认设置', 'success');
            await refreshOverviewQuiet();
            await loadSettings();
          } catch (err) {
            if (err.status !== 401) toast(err.message || '恢复失败', 'error');
            setRuntimeBusy(false);
          }
        });
      });

      previewButtons.forEach((button) => {
        button.addEventListener('click', () => {
          setRuntimeError('');
          let draft;
          try {
            const recognitionPane = $('[data-settings-pane="recognition"]', container);
            draft = {
              settings: collectRuntimeSettings(recognitionPane),
              advanced_rules: collectAdvancedRules(recognitionPane),
            };
          } catch (err) {
            setRuntimeError(err.message);
            toast(err.message, 'error');
            return;
          }
          openRecognitionPreview(draft);
        });
      });

      const syncFeatureVisibility = () => {
        $$('[data-feature-toggle]', container).forEach((input) => {
          const feature = input.dataset.featureToggle;
          const enabled = input.checked;
          const body = $(`[data-feature-body="${feature}"]`, container);
          const offNote = $(`[data-feature-off="${feature}"]`, container);
          const card = input.closest('.feature-card');
          if (body) body.hidden = !enabled;
          if (offNote) offNote.hidden = enabled;
          if (card) card.classList.toggle('is-disabled', !enabled);
        });
        const javToggle = $('[data-feature-toggle="jav"]', container);
        const cat3Toggle = $('[data-feature-toggle="cat3"]', container);
        const warning = byId('dual-disabled-warning');
        if (warning && javToggle && cat3Toggle) {
          warning.hidden = javToggle.checked || cat3Toggle.checked;
        }
      };
      $$('[data-feature-toggle]', container).forEach((input) => {
        input.addEventListener('change', syncFeatureVisibility);
      });
      syncFeatureVisibility();

      const setRuntimeFieldValue = (key, value) => {
        const input = $(`[data-config-key="${key}"]`, container);
        if (!input) return;
        const type = input.dataset.configType;
        if (type === 'bool') input.checked = Boolean(value);
        else if (type === 'list') input.value = (value || []).join('\n');
        else input.value = value;
      };
      const defaultRuntime = (key) => (configMap[key] ? configMap[key].default : undefined);
      const setAdvPathValue = (path, value, type) => {
        const input = $(`[data-adv-path="${path}"]`, container);
        if (!input) return;
        if (type === 'list') input.value = (value || []).join('\n');
        else if (type === 'ranges') input.value = (value || []).map((pair) => `${pair[0]}-${pair[1]}`).join('\n');
        else input.value = value === undefined || value === null ? '' : value;
      };

      const resetGroupDraft = (group) => {
        setRuntimeError('');
        if (group === 'common') {
          ['auto_archive_threshold', 'video_extensions', 'ignore_extensions'].forEach((key) => {
            setRuntimeFieldValue(key, defaultRuntime(key));
          });
        } else if (group === 'jav') {
          setRuntimeFieldValue('jav_enabled', defaultRuntime('jav_enabled'));
          const def = defaults.jav || {};
          setAdvPathValue('jav.pattern', def.pattern, 'text');
          setAdvPathValue('jav.suffix_markers', def.suffix_markers, 'list');
          setAdvPathValue('jav.exclude_labels', def.exclude_labels, 'list');
          setAdvPathValue('jav.domain_suffixes', def.domain_suffixes, 'list');
          setAdvPathValue('jav.reject_number_ranges', def.reject_number_ranges, 'ranges');
          applyPresetWeights('jav', 'default');
          syncFeatureVisibility();
        } else if (group === 'cat3') {
          setRuntimeFieldValue('cat3_enabled', defaultRuntime('cat3_enabled'));
          setRuntimeFieldValue('cat3_noise_words', defaultRuntime('cat3_noise_words'));
          const defNaming = defaults.naming || {};
          setAdvPathValue('naming.cat3_chinese', defNaming.cat3_chinese, 'text');
          setAdvPathValue('naming.cat3_english', defNaming.cat3_english, 'text');
          const def = defaults.cat3 || {};
          setAdvPathValue('cat3.year_min', def.year_min, 'int');
          setAdvPathValue('cat3.year_max', def.year_max, 'int');
          applyPresetWeights('cat3', 'default');
          syncFeatureVisibility();
        } else if (group === 'probe') {
          setRuntimeFieldValue('ffprobe_timeout_seconds', defaultRuntime('ffprobe_timeout_seconds'));
          setRuntimeFieldValue('ignore_directories', defaultRuntime('ignore_directories'));
          const def = defaults.scan || {};
          setAdvPathValue('scan.ffprobe_executable', def.ffprobe_executable, 'text');
          setAdvPathValue('scan.subtitle_extensions', def.subtitle_extensions, 'list');
          setAdvPathValue('scan.image_extensions', def.image_extensions, 'list');
          setAdvPathValue('scan.nfo_extensions', def.nfo_extensions, 'list');
        }
        toast('已填入本组默认值，请点击「预览并应用」使其生效', 'success');
      };
      $$('[data-reset-group]', container).forEach((button) => {
        button.addEventListener('click', () => resetGroupDraft(button.dataset.resetGroup));
      });

      $$('[data-weight-preset]', container).forEach((select) => {
        select.addEventListener('change', () => {
          const kind = select.dataset.weightPreset;
          if (select.value === 'custom') {
            updatePresetDesc(kind);
            return;
          }
          applyPresetWeights(kind, select.value);
        });
      });
      syncWeightPresetFromInputs('jav');
      syncWeightPresetFromInputs('cat3');

      const quickTestBtn = byId('quick-test-btn');
      const quickTestStatus = byId('quick-test-status');
      const quickTestInput = byId('quick-test-name');
      const quickTestResult = byId('quick-test-result');
      const QUICK_TEST_DEBOUNCE_MS = 400;
      let quickTestTimer = null;
      let quickTestController = null;
      let lastQuickTestQuery = '';

      const setQuickTestStatus = (message) => {
        if (!quickTestStatus) return;
        quickTestStatus.textContent = message || '';
        quickTestStatus.classList.toggle('is-visible', Boolean(message));
        quickTestStatus.setAttribute('aria-hidden', message ? 'false' : 'true');
      };
      const setQuickTestBusy = (busy) => {
        quickTestBtn.disabled = busy;
        quickTestBtn.classList.toggle('is-loading', busy);
      };

      const renderQuickTestResult = (row) => {
        const modeLabel = currentTmdbEnabled ? '在线测试（TMDB 辅助）' : '在线测试';
        quickTestResult.innerHTML = `<div class="preview-row ${row.changed ? 'is-changed' : ''}">
          <div class="preview-row-head">
            <span class="preview-name">${escapeHtml(row.name)}</span>
            <span class="preview-row-badges">
              ${badge(modeLabel, 'neutral')}
              ${row.changed ? badge('与当前规则不同', 'warning') : badge('与当前规则一致', 'neutral')}
            </span>
          </div>
          <div class="preview-side">
            <span class="preview-tag">草稿规则识别结果</span>
            ${previewResultHtml(row.after)}
          </div>
        </div>`;
        quickTestResult.classList.remove('is-updating');
        quickTestResult.hidden = false;
      };

      const resetQuickTestUi = () => {
        if (quickTestController) {
          quickTestController.abort();
          quickTestController = null;
        }
        lastQuickTestQuery = '';
        setQuickTestStatus('');
        quickTestResult.hidden = true;
        quickTestResult.innerHTML = '';
        quickTestResult.classList.remove('is-updating');
        setQuickTestBusy(false);
      };

      const cancelQuickTestPending = () => {
        if (quickTestTimer) {
          clearTimeout(quickTestTimer);
          quickTestTimer = null;
        }
        if (quickTestController) {
          quickTestController.abort();
          quickTestController = null;
        }
        setQuickTestBusy(false);
      };

      const executeQuickTest = async (force) => {
        if (!document.body.contains(quickTestInput)) return;
        const name = quickTestInput.value.trim();
        if (!name) {
          resetQuickTestUi();
          return;
        }
        if (!force && name === lastQuickTestQuery && !quickTestResult.hidden) {
          return;
        }
        let draft;
        try {
          const recognitionPane = $('[data-settings-pane="recognition"]', container);
          draft = {
            settings: collectRuntimeSettings(recognitionPane),
            advanced_rules: collectAdvancedRules(recognitionPane),
          };
        } catch (err) {
          toast(err.message, 'error');
          return;
        }
        if (quickTestController) quickTestController.abort();
        const controller = new AbortController();
        quickTestController = controller;
        lastQuickTestQuery = name;
        quickTestResult.classList.add('is-updating');
        setQuickTestBusy(true);
        setQuickTestStatus(currentTmdbEnabled ? '正在查询 TMDB…' : '正在识别…');
        try {
          const preview = await api('/api/settings/recognition/preview', {
            method: 'POST',
            body: {
              settings: draft.settings,
              advanced_rules: draft.advanced_rules,
              samples: [name],
            },
            signal: controller.signal,
          });
          if (controller.signal.aborted) return;
          const row = (preview.comparison || [])[0];
          if (!row) throw new Error('没有返回预览结果');
          renderQuickTestResult(row);
        } catch (err) {
          if (err.name === 'AbortError' || controller.signal.aborted) return;
          lastQuickTestQuery = '';
          if (err.status !== 401) {
            quickTestResult.classList.remove('is-updating');
            quickTestResult.innerHTML = `<p class="form-error">${escapeHtml(err.message || '测试失败')}</p>`;
            quickTestResult.hidden = false;
          }
        } finally {
          if (quickTestController === controller) {
            quickTestController = null;
            setQuickTestBusy(false);
            setQuickTestStatus('');
          }
        }
      };

      if (quickTestBtn) {
        quickTestBtn.addEventListener('click', () => {
          if (quickTestTimer) {
            clearTimeout(quickTestTimer);
            quickTestTimer = null;
          }
          if (!quickTestInput.value.trim()) {
            toast('请输入要测试的文件名', 'error');
            return;
          }
          executeQuickTest(true);
        });
        quickTestInput.addEventListener('input', () => {
          if (quickTestTimer) {
            clearTimeout(quickTestTimer);
            quickTestTimer = null;
          }
          cancelQuickTestPending();
          setQuickTestStatus('');
          if (!quickTestInput.value.trim()) {
            resetQuickTestUi();
            return;
          }
          quickTestTimer = setTimeout(() => {
            quickTestTimer = null;
            executeQuickTest(false);
          }, QUICK_TEST_DEBOUNCE_MS);
        });
        quickTestInput.addEventListener('keydown', (event) => {
          if (event.key === 'Enter') {
            event.preventDefault();
            if (quickTestTimer) {
              clearTimeout(quickTestTimer);
              quickTestTimer = null;
            }
            if (!quickTestInput.value.trim()) {
              toast('请输入要测试的文件名', 'error');
              return;
            }
            executeQuickTest(true);
          }
        });
      }

      const tmdbSaveBtn = byId('tmdb-save-btn');
      const tmdbClearBtn = byId('tmdb-clear-btn');
      const tmdbError = byId('tmdb-settings-error');
      const setTmdbError = (message) => {
        if (!tmdbError) return;
        tmdbError.textContent = message || '';
        tmdbError.hidden = !message;
      };
      const tmdbTestBtn = byId('tmdb-test-btn');
      const tmdbTestResult = byId('tmdb-test-result');
      if (tmdbSaveBtn) {
        if (tmdbTestBtn) {
          tmdbTestBtn.addEventListener('click', async () => {
            setTmdbError('');
            if (tmdbTestResult) {
              tmdbTestResult.hidden = true;
              tmdbTestResult.textContent = '';
            }
            const token = byId('tmdb-access-token').value.trim();
            const apiKey = byId('tmdb-api-key').value.trim();
            tmdbTestBtn.disabled = true;
            tmdbTestBtn.textContent = '测试中…';
            try {
              const result = await api('/api/settings/tmdb/test', {
                method: 'POST',
                body: { access_token: token || null, api_key: apiKey || null },
              });
              if (tmdbTestResult) {
                tmdbTestResult.textContent = result.message || (result.ok ? 'TMDB 凭据可用' : 'TMDB 凭据不可用');
                tmdbTestResult.className = `form-hint tmdb-test-result ${result.ok ? 'is-ok' : 'is-error'}`;
                tmdbTestResult.hidden = false;
              }
            } catch (err) {
              if (err.status !== 401 && tmdbTestResult) {
                tmdbTestResult.textContent = err.message || '测试失败';
                tmdbTestResult.className = 'form-hint tmdb-test-result is-error';
                tmdbTestResult.hidden = false;
              }
            } finally {
              tmdbTestBtn.disabled = false;
              tmdbTestBtn.textContent = '测试凭据';
            }
          });
        }
        tmdbSaveBtn.addEventListener('click', async () => {
          setTmdbError('');
          const token = byId('tmdb-access-token').value.trim();
          const apiKey = byId('tmdb-api-key').value.trim();
          const language = byId('tmdb-language').value;
          const timeoutRaw = byId('tmdb-timeout-seconds').value.trim();
          const cacheRaw = byId('tmdb-cache-days').value.trim();
          const timeoutSeconds = Number(timeoutRaw);
          const cacheDays = Number(cacheRaw);
          if (!Number.isInteger(timeoutSeconds) || timeoutSeconds < 1 || timeoutSeconds > 60) {
            setTmdbError('请求超时必须是 1–60 之间的整数秒');
            return;
          }
          if (!Number.isInteger(cacheDays) || cacheDays < 0 || cacheDays > 3650) {
            setTmdbError('结果缓存天数必须是 0–3650 之间的整数');
            return;
          }
          const enabled = byId('tmdb-enabled').checked;
          tmdbSaveBtn.disabled = true;
          tmdbSaveBtn.textContent = '保存中…';
          try {
            const result = await api('/api/settings/tmdb', {
              method: 'POST',
              body: {
                access_token: token || null,
                api_key: apiKey || null,
                language,
                timeout_seconds: timeoutSeconds,
                cache_days: cacheDays,
                enabled,
              },
            });
            const tmdb = result.tmdb || {};
            toast(
              tmdb.configured
                ? (tmdb.enabled ? 'TMDB 设置已保存并立即生效' : 'TMDB 设置已保存（当前已关闭）')
                : 'TMDB 参数已保存；尚未配置凭据',
              tmdb.configured ? 'success' : 'info',
            );
            await loadSettings();
          } catch (err) {
            if (err.status !== 401) setTmdbError(err.message || '保存 TMDB 设置失败');
            tmdbSaveBtn.disabled = false;
            tmdbSaveBtn.textContent = '保存 TMDB 设置';
          }
        });
        tmdbClearBtn.addEventListener('click', async () => {
          if (!window.confirm('确认清除 WebUI 保存的 TMDB 凭据？语言、超时、缓存与启停参数会保留，清除后 TMDB 将停用。')) return;
          setTmdbError('');
          tmdbSaveBtn.disabled = true;
          tmdbClearBtn.disabled = true;
          try {
            await api('/api/settings/tmdb', { method: 'POST', body: { clear: true } });
            toast('WebUI 保存的 TMDB 凭据已清除', 'success');
            await loadSettings();
          } catch (err) {
            if (err.status !== 401) setTmdbError(err.message || '清除 TMDB 凭据失败');
            tmdbSaveBtn.disabled = false;
            tmdbClearBtn.disabled = false;
          }
        });
      }

      const usernameForm = byId('username-form');
      if (usernameForm) {
        usernameForm.addEventListener('submit', async (event) => {
          event.preventDefault();
          const error = byId('username-error');
          const button = byId('username-submit');
          error.hidden = true;
          const newUsername = byId('username-new').value.trim();
          const currentPassword = byId('username-password').value;
          if (!newUsername || !currentPassword) {
            error.textContent = '请填写新用户名和当前密码';
            error.hidden = false;
            return;
          }
          button.disabled = true;
          button.textContent = '更新中…';
          try {
            const result = await api('/api/account/username', {
              method: 'POST',
              body: { new_username: newUsername, current_password: currentPassword },
            });
            state.user = result.username;
            showAppView();
            toast('用户名已更新，请使用新用户名登录，其他会话已失效', 'success');
            await loadSettings();
          } catch (err) {
            if (err.status !== 401) {
              error.textContent = err.message || '用户名修改失败';
              error.hidden = false;
            }
          } finally {
            button.disabled = false;
            button.textContent = '更新用户名';
          }
        });
      }

      const form = byId('password-form');
      if (form) {
        form.addEventListener('submit', async (event) => {
          event.preventDefault();
          const error = byId('password-error');
          const button = byId('password-submit');
          error.hidden = true;
          const currentPassword = byId('pw-current').value;
          const newPassword = byId('pw-new').value;
          const confirmPassword = byId('pw-confirm').value;
          if (!currentPassword || !newPassword) {
            error.textContent = '请填写当前密码和新密码';
            error.hidden = false;
            return;
          }
          if (newPassword.length < minLength) {
            error.textContent = `新密码至少需要 ${minLength} 个字符`;
            error.hidden = false;
            return;
          }
          if (newPassword !== confirmPassword) {
            error.textContent = '两次输入的新密码不一致';
            error.hidden = false;
            return;
          }
          button.disabled = true;
          button.textContent = '更新中…';
          try {
            await api('/api/account/password', {
              method: 'POST',
              body: { current_password: currentPassword, new_password: newPassword },
            });
            form.reset();
            resetPasswordVisibility(form);
            toast('登录密码已更新，其他会话已失效', 'success');
          } catch (err) {
            if (err.status !== 401) {
              error.textContent = err.message || '密码修改失败';
              error.hidden = false;
            }
          } finally {
            button.disabled = false;
            button.textContent = '更新密码';
          }
        });
      }
    } catch (err) {
      if (err.status !== 401) {
        showEmpty(container, '设置加载失败', err.message || '请稍后重试');
      }
    }
  }

  function previewResultHtml(result) {
    const auto = result.decision === 'AUTO_CANDIDATE';
    const decisionLabel = auto ? '自动归档候选' : '需人工审核';
    const tone = auto ? 'success' : 'warning';
    const typeTone = result.media_type === 'JAV' ? 'primary' : result.media_type === 'CAT3' ? 'info' : 'neutral';
    const name = result.suggested_name || '（无正式名称）';
    const warnings = (result.warnings || []).length
      ? `<span>告警：${escapeHtml(result.warnings.join('；'))}</span>`
      : '';
    return `<div class="preview-result">
      <div class="preview-result-head">
        ${badge(result.media_type || 'UNKNOWN', typeTone)}
        <strong>${escapeHtml(name)}</strong>
        ${badge(decisionLabel, tone)}
      </div>
      <div class="item-meta">
        <span>置信度 ${Number(result.confidence || 0).toFixed(2)}</span>
        ${warnings}
      </div>
    </div>`;
  }

  let pendingRecognitionDraft = null;

  function renderPreviewModal(preview, draft) {
    const activeDraft = { ...draft, samples: preview.samples || draft.samples || [] };
    pendingRecognitionDraft = activeDraft;
    const comparison = preview.comparison || [];
    const rows = comparison.length
      ? comparison
          .map(
            (row) => `<div class="preview-row ${row.changed ? 'is-changed' : ''}">
              <div class="preview-row-head">
                <span class="preview-name">${escapeHtml(row.name)}</span>
                ${row.changed ? badge('结果变化', 'warning') : badge('无变化', 'neutral')}
              </div>
              <div class="preview-compare">
                <div class="preview-side"><span class="preview-tag">当前规则</span>${previewResultHtml(row.before)}</div>
                <div class="preview-arrow">→</div>
                <div class="preview-side"><span class="preview-tag">应用后规则</span>${previewResultHtml(row.after)}</div>
              </div>
            </div>`,
          )
          .join('')
      : '<div class="empty-state"><strong>没有可预览的样本</strong></div>';
    const samplesText = (preview.samples || []).join('\n');

    openModal(`<div class="modal preview-modal" role="dialog" aria-modal="true" aria-labelledby="preview-modal-title">
      <div class="modal-head">
        <div>
          <h2 id="preview-modal-title">识别结果预览</h2>
          <p>以下为应用草稿规则后对新文件名与现有条目的分类效果，尚未保存。</p>
        </div>
        <button class="icon-btn" id="preview-close" type="button" aria-label="关闭">×</button>
      </div>
      <div class="preview-toolbar">
        <label class="field" for="preview-samples">
          <span>测试文件名（每行一个，可修改后重新生成预览）</span>
          <textarea id="preview-samples" rows="4" class="mono" spellcheck="false">${escapeHtml(samplesText)}</textarea>
        </label>
        <div class="settings-actions" style="margin-top:10px">
          <button class="btn btn-outline btn-sm" id="preview-refresh-btn" type="button">重新生成预览</button>
          ${badge(`${preview.changed_count || 0} 项结果变化`, preview.changed_count ? 'warning' : 'success')}
        </div>
      </div>
      <div class="preview-list">${rows}</div>
      <div class="settings-pane-actions" style="margin-top:18px">
        <button class="btn btn-outline" id="preview-cancel-btn" type="button">取消</button>
        <button class="btn btn-primary" id="preview-apply-btn" type="button">确认应用设置</button>
      </div>
    </div>`);

    const root = byId('modal-root');
    root.onclick = (event) => {
      if (event.target === root) {
        pendingRecognitionDraft = null;
        closeModal();
      }
    };
    byId('preview-close').addEventListener('click', () => {
      pendingRecognitionDraft = null;
      closeModal();
    });
    byId('preview-cancel-btn').addEventListener('click', () => {
      pendingRecognitionDraft = null;
      closeModal();
    });
    byId('preview-refresh-btn').addEventListener('click', async () => {
      const samples = byId('preview-samples')
        .value.split(/\r?\n/)
        .map((entry) => entry.trim())
        .filter(Boolean);
      if (!samples.length) {
        toast('请至少提供一个测试文件名', 'error');
        return;
      }
      const button = byId('preview-refresh-btn');
      button.disabled = true;
      button.textContent = currentTmdbEnabled ? '正在查询 TMDB…' : '预览中…';
      pendingRecognitionDraft = { ...activeDraft, samples };
      try {
        const updated = await api('/api/settings/recognition/preview', {
          method: 'POST',
          body: {
            settings: activeDraft.settings,
            advanced_rules: activeDraft.advanced_rules,
            samples,
          },
        });
        renderPreviewModal(updated, { ...activeDraft, samples });
      } catch (err) {
        if (err.status !== 401) toast(err.message || '预览失败', 'error');
        button.disabled = false;
        button.textContent = '重新生成预览';
      }
    });
    byId('preview-apply-btn').addEventListener('click', async () => {
      const button = byId('preview-apply-btn');
      button.disabled = true;
      button.textContent = '应用中…';
      try {
        await api('/api/settings/recognition/apply', {
          method: 'POST',
          body: {
            settings: activeDraft.settings,
            advanced_rules: activeDraft.advanced_rules,
            preview_samples: activeDraft.samples,
          },
        });
        toast('识别规则已应用，后台将在下一周期生效', 'success');
        pendingRecognitionDraft = null;
        closeModal();
        await refreshOverviewQuiet();
        await loadSettings();
      } catch (err) {
        if (err.status !== 401) toast(err.message || '应用失败', 'error');
        button.disabled = false;
        button.textContent = '确认应用设置';
      }
    });
  }

  async function openRecognitionPreview(draft) {
    pendingRecognitionDraft = draft;
    openModal(`<div class="modal preview-modal"><div class="loading"><div class="spinner"></div>${currentTmdbEnabled ? '正在查询 TMDB…（生成识别预览）' : '正在生成识别预览…'}</div></div>`);
    try {
      const preview = await api('/api/settings/recognition/preview', {
        method: 'POST',
        body: { settings: draft.settings, advanced_rules: draft.advanced_rules },
      });
      renderPreviewModal(preview, draft);
    } catch (err) {
      pendingRecognitionDraft = null;
      closeModal();
      if (err.status !== 401) toast(err.message || '生成预览失败', 'error');
    }
  }

  async function init() {
    bindLogin();
    bindShell();
    enhancePasswordInputs(document);
    readRouteIntoState();
    try {
      const me = await api('/api/me');
      state.user = me.username;
      if (state.view === 'login') {
        const next = normalizeNext(new URLSearchParams(window.location.search).get('next')) || '/dashboard';
        window.history.replaceState({ view: 'route' }, '', next);
        readRouteIntoState();
      }
      showAppView();
      applyView(state.view);
      await refreshOverviewQuiet();
      await loadCurrentView();
    } catch (err) {
      showLoginWithNext(null);
    }
  }

  document.addEventListener('DOMContentLoaded', init);
})();
