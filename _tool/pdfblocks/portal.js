/* 统一工作台内嵌导航与跨页同步：单顶栏零叠层设计 */
(() => {
  const embedded = new URLSearchParams(location.search).get('embed') === '1';
  if (embedded) {
    document.documentElement.classList.add('portal-embedded');
    document.addEventListener('click', (e) => {
      const a = e.target.closest('a[href]');
      if (!a) return;
      const u = new URL(a.href, location.href);
      if (u.origin !== location.origin) return;
      if (u.pathname === '/' || u.pathname === '/index.html') {
        e.preventDefault();
        window.parent.postMessage({ type: 'portal-close' }, location.origin);
      } else if (['/rules.html', '/accounts.html'].includes(u.pathname)) {
        e.preventDefault();
        window.parent.postMessage({
          type: 'portal-open',
          url: u.pathname + u.search,
          label: a.textContent.trim() || '业务工作区'
        }, location.origin);
      }
    });
    return;
  }

  let panel = null;
  let lastOpenedPath = '';

  function placePanel() {
    if (!panel) return;
    const bar = document.querySelector('.app-topbar') || document.querySelector('.bar') || document.querySelector('header');
    panel.style.top = Math.ceil(bar ? bar.getBoundingClientRect().bottom : 56) + 'px';
  }
  window.addEventListener('resize', placePanel);
  if (window.ResizeObserver) {
    const bar = document.querySelector('.app-topbar') || document.querySelector('.bar') || document.querySelector('header');
    if (bar) new ResizeObserver(placePanel).observe(bar);
  }

  function syncTopNav(activeKey) {
    document.querySelectorAll('[data-nav-key]').forEach((el) => {
      el.classList.toggle('is-active', el.dataset.navKey === activeKey);
    });
  }

  function closePanel() {
    if (panel) panel.hidden = true;
    document.body.classList.remove('portal-panel-open');
    syncTopNav('workbench');
    window.dispatchEvent(new CustomEvent('portal:panel-closed', { detail: { path: lastOpenedPath } }));
  }

  function openPanel(url, label, opts = {}) {
    if (!panel) {
      panel = document.createElement('section');
      panel.id = 'portalPanel';
      panel.innerHTML = '<iframe title="业务工作区" id="portalFrame"></iframe>';
      document.body.append(panel);
    }
    const parsed = new URL(url, location.href);
    parsed.searchParams.set('embed', '1');
    lastOpenedPath = parsed.pathname;
    const frame = panel.querySelector('#portalFrame');
    const forceReload = Boolean(opts.reload) || ['/table-review.html', '/rules.html', '/accounts.html'].includes(parsed.pathname);
    if (frame.dataset.url !== parsed.href || forceReload) {
      frame.src = parsed.href;
      frame.dataset.url = parsed.href;
    }
    panel.hidden = false;
    document.body.classList.add('portal-panel-open');
    placePanel();

    if (parsed.pathname === '/rules.html' || parsed.pathname === '/table-rules.html') {
      syncTopNav('rules');
    } else if (parsed.pathname === '/accounts.html') {
      syncTopNav('accounts');
    } else {
      syncTopNav('workbench');
    }
    window.dispatchEvent(new CustomEvent('portal:panel-opened', { detail: { path: parsed.pathname, url: parsed.href, label: label || '' } }));
  }

  window.PortalNavigation = {
    open: openPanel,
    close: closePanel,
    isOpen: () => Boolean(panel && !panel.hidden),
    syncNav: syncTopNav,
  };

  window.addEventListener('message', (event) => {
    if (event.origin !== location.origin || !event.data || typeof event.data !== 'object') return;
    const msg = event.data;
    if (msg.type === 'portal-close') {
      closePanel();
    } else if (msg.type === 'portal-open' && msg.url) {
      openPanel(msg.url, msg.label || '业务工作区', { reload: true });
    } else if (msg.type === 'rules-saved') {
      window.dispatchEvent(new CustomEvent('portal:rules-saved', { detail: msg }));
    } else if (msg.type === 'table-review-updated') {
      window.dispatchEvent(new CustomEvent('portal:table-updated', { detail: msg }));
    }
  });

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && panel && !panel.hidden) closePanel();
  });

  document.addEventListener('click', (e) => {
    const a = e.target.closest('a[href]');
    if (a) {
      const u = new URL(a.href, location.href);
      if (u.origin === location.origin && ['/rules.html', '/accounts.html'].includes(u.pathname)) {
        e.preventDefault();
        openPanel(u.href, a.textContent.trim());
        return;
      }
    }
    const tab = e.target.closest('[data-v]');
    if (tab && tab.dataset.v !== 'table') closePanel();
  });

  (async () => {
    try {
      const r = await fetch('/api/auth/status').then((res) => res.json());
      if (!r.enabled) return;
      if (!r.user) {
        location.replace('/login.html');
        return;
      }
      const host = document.querySelector('#topbarRight') || document.querySelector('.app-topbar') || document.querySelector('.bar') || document.querySelector('header') || document.body;
      const area = document.createElement('div');
      area.className = 'portal-session';

      const userPill = document.createElement('span');
      userPill.className = 'portal-user';
      userPill.textContent = r.user.name + ' · ' + (r.user.role === 'admin' ? '管理员' : '审查员');
      area.append(userPill);

      if (r.user.role === 'admin') {
        const a = document.createElement('a');
        a.href = '/accounts.html';
        a.dataset.navKey = 'accounts';
        a.className = 'topbar-link';
        a.textContent = '账号管理';
        area.append(a);
      } else {
        document.querySelectorAll('a[href="/rules.html"],a[href="/table-rules.html"],[data-nav-key="rules"]').forEach((el) => {
          el.hidden = true;
        });
      }

      const logout = document.createElement('button');
      logout.type = 'button';
      logout.className = 'portal-logout';
      logout.textContent = '退出';
      logout.onclick = async () => {
        await fetch('/api/auth/logout', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: '{}',
        });
        location.replace('/login.html');
      };
      area.append(logout);
      host.append(area);
    } catch (e) {
      console.error('账号状态读取失败', e);
    }
  })();
})();
