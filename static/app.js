(() => {
  const chat = document.getElementById('chat');
  const form = document.getElementById('composer');
  const input = document.getElementById('message-input');
  const sendBtn = document.getElementById('send');
  const modelLabel = document.getElementById('model-label');
  const themeSelect = document.getElementById('theme-select');
  const summaryBox = document.getElementById('chat-summary');
  const funFact = document.getElementById('fun-fact');
  const funFactBtn = document.getElementById('fact-refresh');
  const goalBox = document.getElementById('chat-goal');
  // Auth controls
  const authLoggedOut = document.getElementById('auth-logged-out');
  const authLoggedIn = document.getElementById('auth-logged-in');
  const authUser = document.getElementById('auth-username');
  const authPass = document.getElementById('auth-password');
  const whoami = document.getElementById('whoami');
  const btnLogin = document.getElementById('btn-login');
  const btnRegister = document.getElementById('btn-register');
  const btnLogout = document.getElementById('btn-logout');
  const chatSelect = document.getElementById('chat-select');
  const btnNewChat = document.getElementById('btn-new-chat');
  const authMenuBtn = document.getElementById('auth-menu-btn');
  const authMenu = document.getElementById('auth-menu');
  const userMenuBtn = document.getElementById('user-menu-btn');
  const userMenu = document.getElementById('user-menu');
  const authError = document.getElementById('auth-error');
  const logoutError = document.getElementById('logout-error');

  const STATE = {
    model: 'qwen2:1.5b',
    pending: false,
    chatId: null,
    authed: false,
  };

  modelLabel.textContent = `Model: ${STATE.model}`;
  // Theme boot (only photo themes allowed)
  const allowedThemes = ['forest', 'city'];
  const savedTheme = localStorage.getItem('theme');
  const bootTheme = allowedThemes.includes(savedTheme) ? savedTheme : 'forest';
  document.documentElement.setAttribute('data-theme', bootTheme);
  if (themeSelect) themeSelect.value = bootTheme;

  function row(html, role = 'bot') {
    const el = document.createElement('div');
    el.className = 'row';
    el.innerHTML = `<div class="bubble ${role === 'user' ? 'from-user' : 'from-bot'}"><p>${html}</p></div>`;
    return el;
  }

  function escapeHTML(s) {
    return s
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/\"/g, '&quot;')
      .replace(/'/g, '&#039;');
  }

  function scrollToBottom() { chat.scrollTop = chat.scrollHeight; }

  function setPending(v) {
    STATE.pending = v; sendBtn.disabled = v; input.disabled = v && input.value.trim() === '';
  }

  // Menu toggling
  function toggleMenu(menu, open) {
    if (!menu) return;
    const willOpen = typeof open === 'boolean' ? open : menu.hidden;
    menu.hidden = !willOpen;
  }
  function closeAllMenus() { toggleMenu(authMenu, false); toggleMenu(userMenu, false); }
  document.addEventListener('click', (e) => {
    const withinAuthMenu = authMenu?.contains(e.target) || authMenuBtn?.contains(e.target);
    const withinUserMenu = userMenu?.contains(e.target) || userMenuBtn?.contains(e.target);
    if (!withinAuthMenu) toggleMenu(authMenu, false);
    if (!withinUserMenu) toggleMenu(userMenu, false);
  });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeAllMenus(); });

  // Welcome message helper (non-persistent)
  function showWelcomeIfEmpty() {
    if (!chat) return;
    if (chat.children.length > 0) return;
    const msg = "Welcome — I'm here with you. When you're ready, share how you're feeling or what you need.";
    chat.appendChild(row(escapeHTML(msg), 'bot'));
  }

  // Toasts (errors/info)
  const toastArea = document.getElementById('toast-area');
  function toast(message, type = 'error', timeoutMs = 6000) {
    if (!toastArea || !message) return;
    const t = document.createElement('div');
    t.className = `toast ${type}`;
    const span = document.createElement('div');
    span.className = 'msg';
    span.textContent = String(message);
    const btn = document.createElement('button');
    btn.className = 'close';
    btn.setAttribute('aria-label', 'Close');
    btn.textContent = '×';
    btn.addEventListener('click', () => t.remove());
    t.appendChild(span);
    t.appendChild(btn);
    toastArea.appendChild(t);
    if (timeoutMs > 0) setTimeout(() => t.remove(), timeoutMs);
  }

  // Theme switching (restrict to photo themes)
  themeSelect?.addEventListener('change', () => {
    const v = themeSelect.value;
    const t = allowedThemes.includes(v) ? v : 'forest';
    document.documentElement.setAttribute('data-theme', t);
    localStorage.setItem('theme', t);
    if (v !== t && themeSelect) themeSelect.value = t;
  });

  // API helper (with cookies)
  async function api(path, opts = {}) {
    const res = await fetch(path, { credentials: 'include', ...opts });
    const json = await res.json().catch(() => ({}));
    if (!res.ok) throw Object.assign(new Error(json.error || res.statusText), { status: res.status, data: json });
    return json;
  }

  // Auth + chats
  async function refreshAuthAndChats() {
    try {
      const me = await api('/api/me');
      STATE.authed = !!me.authenticated;
      STATE.username = me.username;
    } catch { STATE.authed = false; STATE.username = null; }

    if (!STATE.authed) {
      if (authLoggedOut) { authLoggedOut.hidden = false; authLoggedOut.style.display = ''; }
      if (authLoggedIn) { authLoggedIn.hidden = true; authLoggedIn.style.display = 'none'; }
      if (authMenuBtn) authMenuBtn.style.display = '';
      if (userMenuBtn) userMenuBtn.style.display = 'none';
      whoami.textContent = 'guest';
      chatSelect.innerHTML = '';
      // Enable guest mode (no persistence)
      STATE.chatId = 'guest';
      // Ensure menus are closed when logged out
      toggleMenu(authMenu, false); toggleMenu(userMenu, false);
      // Show a friendly welcome in the empty chat area
      if (chat) { chat.innerHTML = ''; showWelcomeIfEmpty(); }
      return;
    }

    if (authLoggedOut) { authLoggedOut.hidden = true; authLoggedOut.style.display = 'none'; }
    if (authLoggedIn) { authLoggedIn.hidden = false; authLoggedIn.style.display = ''; }
    if (authMenuBtn) authMenuBtn.style.display = 'none';
    if (userMenuBtn) userMenuBtn.style.display = '';
    whoami.textContent = STATE.username || 'user';
    // Hide any lingering sign-in dropdown when authenticated
    toggleMenu(authMenu, false);

    const { chats } = await api('/api/chats');
    chatSelect.innerHTML = '';
    chats.forEach(c => {
      const opt = document.createElement('option');
      opt.value = c.id; opt.textContent = c.title || `Chat ${c.id}`;
      chatSelect.appendChild(opt);
    });
    if (!chats.length) {
      await api('/api/chats', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title: 'New Chat' }) });
      return refreshAuthAndChats();
    }
    if (!STATE.chatId) STATE.chatId = chats[0].id;
    chatSelect.value = String(STATE.chatId);
    await loadChat(STATE.chatId);
  }

  async function loadChat(chatId) {
    const data = await api(`/api/chats/${chatId}`);
    // Render messages
    chat.innerHTML = '';
    const msgs = (data.messages || []);
    msgs.forEach(m => {
      const role = m.role === 'user' ? 'user' : 'bot';
      chat.appendChild(row(escapeHTML(m.content), role));
    });
    if (!msgs.length) { showWelcomeIfEmpty(); }
    scrollToBottom();
    // Render insights and goal
    if (summaryBox) summaryBox.textContent = data.summary || '';
    goalBox.textContent = data.chat && data.chat.goal ? data.chat.goal : '';
  }

  // Auth actions
  authMenuBtn?.addEventListener('click', () => toggleMenu(authMenu));
  userMenuBtn?.addEventListener('click', () => toggleMenu(userMenu));

  btnLogin?.addEventListener('click', async () => {
    authError.hidden = true; authError.textContent = '';
    const u = authUser.value.trim(); const p = authPass.value;
    if (!u || !p) { authError.textContent = 'Username and password required'; authError.hidden = false; return; }
    try {
      await api('/api/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ username: u, password: p }) });
      // Clear inputs and fully hide sign-in after success
      authUser.value = '';
      authPass.value = '';
      closeAllMenus();
      await refreshAuthAndChats();
    } catch (e) { const msg = e.data?.error || e.message || 'Login failed'; authError.textContent = msg; authError.hidden = false; toast(msg, 'error'); }
  });
  btnRegister?.addEventListener('click', async () => {
    authError.hidden = true; authError.textContent = '';
    const u = authUser.value.trim(); const p = authPass.value;
    if (!u || !p) { authError.textContent = 'Username and password required'; authError.hidden = false; return; }
    try {
      await api('/api/register', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ username: u, password: p }) });
      closeAllMenus();
      await refreshAuthAndChats();
    } catch (e) { const msg = e.data?.error || e.message || 'Register failed'; authError.textContent = msg; authError.hidden = false; toast(msg, 'error'); }
  });
  btnLogout?.addEventListener('click', async () => {
    logoutError.hidden = true; logoutError.textContent = '';
    try { await api('/api/logout', { method: 'POST' }); closeAllMenus(); await refreshAuthAndChats(); }
    catch (e) { const msg = e.data?.error || e.message || 'Logout failed'; logoutError.textContent = msg; logoutError.hidden = false; toast(msg, 'error'); }
  });
  chatSelect?.addEventListener('change', async () => {
    STATE.chatId = Number(chatSelect.value);
    await loadChat(STATE.chatId);
  });
  btnNewChat?.addEventListener('click', async () => {
    if (!STATE.authed) { toggleMenu(authMenu, true); toast('You can chat as a guest. Sign in to save.', 'error', 5000); return; }
    try {
      const name = prompt('Chat name (leave blank to let AI name it):', '');
      const body = name && name.trim() ? { title: name.trim() } : { use_ai: true, basis: '' };
      await api('/api/chats', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      const { chats } = await api('/api/chats');
      if (Array.isArray(chats) && chats.length) {
        STATE.chatId = chats[0].id;
        chatSelect.innerHTML = '';
        chats.forEach(c => {
          const opt = document.createElement('option');
          opt.value = c.id; opt.textContent = c.title || `Chat ${c.id}`;
          chatSelect.appendChild(opt);
        });
        chatSelect.value = String(STATE.chatId);
        await loadChat(STATE.chatId);
      }
    } catch (e) { toast('Could not create chat: ' + (e.data?.error || e.message), 'error'); }
  });

  // Summary box is a simple text container; no list rendering needed

  // Rough outline: derive list items from AI text
  function deriveSidebarItemsFromAI(aiText) {
    if (!aiText) return [];
    const lines = aiText.split(/\r?\n/).map(l => l.trim()).filter(Boolean);
    const bullets = lines.filter(l => /^[\-\*•]/.test(l)).map(l => l.replace(/^[\-\*•]\s*/, ''));
    const sentences = aiText.split(/[.!?]\s+/).map(s => s.trim()).filter(Boolean);
    const base = bullets.length ? bullets : sentences.slice(0, 5);
    return base.slice(0, 6).map((text, i) => ({ text, tag: i === 0 ? 'top' : undefined }));
  }

  async function sendMessage(text) {
    if (!text || STATE.pending) return;
    // Allow guest usage without persistence
    if (!STATE.authed) { STATE.chatId = 'guest'; }
    setPending(true);

    // Append user message
    const u = row(escapeHTML(text), 'user');
    chat.appendChild(u);
    scrollToBottom();

    // Typing indicator
    const typing = document.createElement('div');
    typing.className = 'typing';
    typing.textContent = 'Thinking…';
    chat.appendChild(typing);
    scrollToBottom();

    try {
      const res = await fetch('/api/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ message: text, model: STATE.model, chat_id: STATE.chatId }),
      });

      const data = await res.json().catch(() => ({}));
      typing.remove();

      if (!res.ok) {
        const err = data && (data.error || res.statusText) || 'Request failed';
        toast(err, 'error');
      } else {
        const ai = data.response || '';
        chat.appendChild(row(escapeHTML(ai), 'bot'));
        if (summaryBox) summaryBox.textContent = data.summary || summaryBox.textContent;
        goalBox.textContent = data.goal || goalBox.textContent;
        // Refresh chat list if title changed
        if (data.chat_title) {
          const { chats } = await api('/api/chats');
          const current = chats.find(c => c.id === data.chat_id);
          if (current) {
            STATE.chatId = current.id;
            chatSelect.innerHTML = '';
            chats.forEach(c => {
              const opt = document.createElement('option');
              opt.value = c.id; opt.textContent = c.title || `Chat ${c.id}`;
              chatSelect.appendChild(opt);
            });
            chatSelect.value = String(STATE.chatId);
          }
        }
      }
      scrollToBottom();
    } catch (e) {
      typing.remove();
      toast(e.message || String(e), 'error');
      scrollToBottom();
    } finally {
      setPending(false);
    }
  }

  // Auto expand textarea height
  function autoresize() {
    input.style.height = 'auto';
    input.style.height = Math.min(input.scrollHeight, 180) + 'px';
  }
  input.addEventListener('input', autoresize);

  // Submit handling
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    input.value = '';
    autoresize();
    sendMessage(text);
  });

  // Enter to send, Shift+Enter for newline
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      form.dispatchEvent(new Event('submit', { cancelable: true }));
    }
  });

  // Initialize auth/chats on load
  refreshAuthAndChats();

  // Light, offline-friendly facts (defaults; can be overridden by /static/facts.txt)
  let FACTS = [
    'A 60‑second slow‑breathing break can calm your nervous system.',
    'A short step outside for daylight helps lift mood and reset focus.',
    'A quick gratitude note can nudge mood upward for hours.',
    'A 5‑minute walk can reduce stress and energize your next task.',
    'Hydration supports energy and attention—sip some water now.',
    'Soft music at ~60–80 BPM can gently slow your breathing rate.',
    'Name how you feel—labeling emotions can reduce their intensity.',
  ];
  let factIdx = Math.floor(Math.random() * FACTS.length);
  function setFactFromIndex() {
    if (!funFact || !FACTS.length) return;
    factIdx = ((factIdx % FACTS.length) + FACTS.length) % FACTS.length;
    funFact.textContent = FACTS[factIdx];
  }
  function nextFact() { factIdx = (factIdx + 1) % FACTS.length; setFactFromIndex(); }

  async function loadFactsFromFile() {
    try {
      const res = await fetch('/static/facts.txt', { cache: 'no-store' });
      if (!res.ok) throw new Error('facts.txt not found');
      const text = await res.text();
      const lines = text.split(/\r?\n/).map(l => l.trim()).filter(l => l && !l.startsWith('#'));
      if (lines.length) { FACTS = lines; factIdx = 0; }
    } catch { /* keep defaults */ }
    setFactFromIndex();
  }
  loadFactsFromFile();
  funFactBtn?.addEventListener('click', nextFact);

})();
