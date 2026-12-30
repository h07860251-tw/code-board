/* 邀請連結互點 — 《藍色星原：旅謠》集結，勇闖奇波巢穴（無框架、無外部依賴） */
(() => {
  'use strict';

  const CLIENT_KEY = 'codeboard.invite.client.v1';
  const OPENED_KEY = 'codeboard.invite.opened.v1';
  const REFRESH_MS = 10000;
  const INVITE_HOST = 'azurpromilia.jimi-global.com';
  const INVITE_OFFICIAL_URL = 'https://azurpromilia.jimi-global.com/';
  const CODE_PATTERN = /^[A-Z0-9]{8}$/;
  const TOKEN_PATTERN = /^[A-Za-z0-9_-]{24,128}$/;
  const ESCAPE_MAP = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

  function esc(value) {
    return String(value ?? '').replace(/[&<>"']/g, (ch) => ESCAPE_MAP[ch]);
  }

  class RequestError extends Error {
    constructor(message, status = 0) {
      super(message);
      this.name = 'RequestError';
      this.status = status;
    }
  }

  // -------------------------------------------------------------------------
  // 瀏覽器識別碼（同時作為張貼者憑證與助力者額度依據）
  // -------------------------------------------------------------------------

  function makeClientToken() {
    const bytes = new Uint8Array(24);
    if (window.crypto && typeof window.crypto.getRandomValues === 'function') {
      window.crypto.getRandomValues(bytes);
    } else {
      for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
    }
    return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
  }

  function loadClientToken() {
    try {
      const saved = window.localStorage.getItem(CLIENT_KEY) || '';
      if (TOKEN_PATTERN.test(saved)) return saved;
      const fresh = makeClientToken();
      window.localStorage.setItem(CLIENT_KEY, fresh);
      return fresh;
    } catch {
      return makeClientToken();
    }
  }

  function readOpened() {
    try {
      const saved = JSON.parse(window.sessionStorage.getItem(OPENED_KEY) || '[]');
      return new Set(Array.isArray(saved) ? saved.filter((id) => typeof id === 'string') : []);
    } catch {
      return new Set();
    }
  }

  function saveOpened() {
    try {
      window.sessionStorage.setItem(OPENED_KEY, JSON.stringify(Array.from(state.opened)));
    } catch {
      /* 無痕模式或空間不足時仍可繼續操作，重新整理後只會忘記「已點過連結」的狀態。 */
    }
  }

  let clientToken = loadClientToken();

  const els = {
    eventCountdown: $('#eventCountdown'),
    heroSummary: $('#heroSummary'),
    jumpToForm: $('#jumpToForm'),
    inviteForm: $('#inviteForm'),
    inviteLinkInput: $('#inviteLinkInput'),
    inviteNickname: $('#inviteNickname'),
    inviteNote: $('#inviteNote'),
    inviteSlots: $('#inviteSlots'),
    inviteSlotsHint: $('#inviteSlotsHint'),
    nicknameCount: $('#nicknameCount'),
    inviteNoteCount: $('#inviteNoteCount'),
    inviteDetect: $('#inviteDetect'),
    inviteDetectText: $('#inviteDetectText'),
    inviteFormError: $('#inviteFormError'),
    inviteSubmit: $('#inviteSubmit'),
    inviteResultSummary: $('#inviteResultSummary'),
    inviteInlineQuota: $('#inviteInlineQuota'),
    inviteOffline: $('#inviteOffline'),
    inviteOfflineText: $('#inviteOfflineText'),
    inviteList: $('#inviteList'),
    quotaContent: $('#quotaContent'),
    confirmDialog: $('#inviteConfirmDialog'),
    confirmIcon: $('#inviteConfirmIcon'),
    confirmTitle: $('#inviteConfirmTitle'),
    confirmMessage: $('#inviteConfirmMessage'),
    confirmOk: $('#inviteConfirmOk'),
    confirmCancel: $('#inviteConfirmCancel'),
    toastStack: $('#toastStack'),
    clipboardHelper: $('#clipboardHelper'),
  };

  const state = {
    invites: [],
    event: null,
    helper: null,
    loaded: false,
    loadError: '',
    tab: 'open',
    kind: 'all',
    clockOffset: 0,
    loadSeq: 0,
    lastRenderedKey: null,
    busyIds: new Set(),
    opened: readOpened(),
    detectedKind: 'activity',
    posting: false,
    freshId: null,
  };

  let confirmResolver = null;
  let freshTimer = null;
  let lastEndKick = 0;

  // -------------------------------------------------------------------------
  // 小工具
  // -------------------------------------------------------------------------

  function now() {
    return Date.now() + state.clockOffset;
  }

  function syncClock(serverNow) {
    if (typeof serverNow === 'number' && Number.isFinite(serverNow)) {
      state.clockOffset = serverNow - Date.now();
    }
  }

  function isEventEnded() {
    if (!state.event) return false;
    return state.event.ended === true || now() >= Number(state.event.ends_at);
  }

  function relativeTime(timestamp, currentMs) {
    const diffSeconds = Math.max(0, Math.floor((currentMs - timestamp) / 1000));
    if (diffSeconds < 60) return '剛剛';
    const minutes = Math.floor(diffSeconds / 60);
    if (minutes < 60) return `${minutes} 分鐘前`;
    const hours = Math.floor(minutes / 60);
    if (hours < 24) return `${hours} 小時前`;
    const days = Math.floor(hours / 24);
    if (days < 7) return `${days} 天前`;
    const date = new Date(timestamp);
    return `${date.getMonth() + 1}月${date.getDate()}日`;
  }

  function timePhrase(timestamp, currentMs, verb) {
    const relative = relativeTime(timestamp, currentMs);
    return relative === '剛剛' ? `剛剛${verb}` : `${relative}${verb}`;
  }

  // -------------------------------------------------------------------------
  // 連結解析（前端即時提示；伺服器會再完整驗證一次）
  // -------------------------------------------------------------------------

  function detectInviteLink(text) {
    const raw = String(text || '').trim();
    if (!raw) return null;
    const match = raw.replace(/&amp;/g, '&').match(/https?:\/\/[^\s<>"']+/);
    if (!match) {
      return { valid: false, reason: '找不到連結，請貼上完整的 https:// 邀請連結。' };
    }
    const candidate = match[0].replace(/[.,;:!?)\]}，。；：！？）】」』]+$/g, '');
    let parsed;
    try {
      parsed = new URL(candidate);
    } catch {
      return { valid: false, reason: '連結格式不正確，請重新從活動頁複製。' };
    }
    const host = parsed.hostname.toLowerCase().replace(/\.$/, '');
    if (!['http:', 'https:'].includes(parsed.protocol) || host !== INVITE_HOST) {
      return { valid: false, reason: '只接受 azurpromilia.jimi-global.com 的官方邀請連結。' };
    }
    if (!['', '/', '/m', '/m/'].includes(parsed.pathname)) {
      return { valid: false, reason: '這看起來不是活動首頁的邀請連結，請在活動頁按「立即邀請」複製。' };
    }
    const inviteCode = (parsed.searchParams.get('inviteCode') || '').trim().toUpperCase();
    const downloadCode = (parsed.searchParams.get('downloadInviteCode') || '').trim().toUpperCase();
    if (!CODE_PATTERN.test(inviteCode)) {
      return { valid: false, reason: '連結裡找不到有效的邀請碼 inviteCode（應為 8 碼英文數字）。' };
    }
    if (downloadCode) {
      if (!CODE_PATTERN.test(downloadCode)) {
        return { valid: false, reason: '下載邀請碼 downloadInviteCode 格式不正確（應為 8 碼英文數字）。' };
      }
      if (downloadCode === inviteCode) {
        return { valid: false, reason: '下載邀請碼不可與邀請碼相同，請重新從活動頁複製。' };
      }
    }
    return {
      valid: true,
      kind: downloadCode ? 'download' : 'activity',
      inviteCode,
      downloadCode,
    };
  }

  // -------------------------------------------------------------------------
  // API
  // -------------------------------------------------------------------------

  async function api(path, { method = 'GET', body } = {}) {
    const options = {
      method,
      headers: { Accept: 'application/json', 'X-Client-Token': clientToken },
      cache: 'no-store',
    };
    if (body !== undefined) {
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(body);
    }
    let response;
    try {
      response = await fetch(path, options);
    } catch {
      throw new RequestError('無法連線到伺服器，請確認網路或服務是否正常。', 0);
    }
    let data = null;
    const text = await response.text();
    if (text) {
      try {
        data = JSON.parse(text);
      } catch {
        data = null;
      }
    }
    if (!response.ok) {
      const message =
        data && typeof data.error === 'string'
          ? data.error
          : `伺服器回應錯誤（${response.status}），請再試一次。`;
      throw new RequestError(message, response.status);
    }
    if (!data || typeof data !== 'object') {
      throw new RequestError('伺服器回應格式不正確，請再試一次。', response.status);
    }
    return data;
  }

  // -------------------------------------------------------------------------
  // 狀態與載入
  // -------------------------------------------------------------------------

  function validateState(data) {
    if (
      !data ||
      typeof data !== 'object' ||
      !Array.isArray(data.invites) ||
      !data.event ||
      typeof data.event !== 'object' ||
      !data.helper ||
      typeof data.helper !== 'object'
    ) {
      throw new RequestError('伺服器回應格式不正確，請再試一次。');
    }
    return data;
  }

  function applyState(data, { force = false } = {}) {
    validateState(data);
    const wasUnloadedOrError = !state.loaded || Boolean(state.loadError) || force;
    syncClock(data.server_now);
    state.invites = data.invites.filter(
      (item) =>
        item &&
        typeof item.id === 'string' &&
        typeof item.url === 'string' &&
        (item.kind === 'activity' || item.kind === 'download')
    );
    state.event = data.event;
    state.helper = data.helper;
    state.loaded = true;
    state.loadError = '';

    const known = new Set(state.invites.map((item) => item.id));
    let openedChanged = false;
    for (const id of Array.from(state.opened)) {
      if (!known.has(id)) {
        state.opened.delete(id);
        openedChanged = true;
      }
    }
    if (openedChanged) saveOpened();

    if (wasUnloadedOrError) state.lastRenderedKey = null;
    renderAll();
  }

  function showOffline(message) {
    els.inviteOfflineText.textContent = message;
    const retry = $('[data-invite-action="retry"]', els.inviteOffline);
    if (retry) {
      retry.disabled = false;
      const label = $('span', retry);
      if (label) label.textContent = '立即重試';
    }
    els.inviteOffline.hidden = false;
  }

  async function loadInvites({ silent = false } = {}) {
    const seq = ++state.loadSeq;
    try {
      const data = await api('/api/invites');
      if (seq !== state.loadSeq) return;
      applyState(data, { force: !state.loaded || Boolean(state.loadError) });
      els.inviteOffline.hidden = true;
    } catch (error) {
      if (seq !== state.loadSeq) return;
      const message =
        error instanceof RequestError && error.status === 0
          ? '無法連線到伺服器，請確認網路或伺服器是否已啟動。'
          : error instanceof RequestError
            ? error.message
            : '載入失敗，請稍後再試。';
      if (!state.loaded) {
        state.loadError = message;
        state.lastRenderedKey = null;
        renderAll();
      }
      showOffline(
        state.loaded ? `${message}（目前顯示的資料可能不是最新，會自動重試）` : message
      );
    }
  }

  async function handleRetry(button) {
    if (button && button.disabled) return;
    let label = null;
    if (button) {
      button.disabled = true;
      label = $('span', button);
      if (label) label.textContent = '重試中…';
    }
    await loadInvites({ silent: false });
    if (button && button.isConnected) {
      button.disabled = false;
      if (label) label.textContent = button.closest('.invite-offline') ? '立即重試' : '重新連線';
    }
  }

  // -------------------------------------------------------------------------
  // 檢視資料
  // -------------------------------------------------------------------------

  function buildView() {
    const all = state.invites;
    const counts = { open: 0, full: 0, owned: 0, helped: 0, all: all.length };
    for (const item of all) {
      if (item.status === 'open') counts.open += 1;
      if (item.status === 'full') counts.full += 1;
      if (item.owned_by_me) counts.owned += 1;
      if (item.helped_by_me) counts.helped += 1;
    }

    const tabBase = all.filter((item) => {
      if (state.tab === 'open') return item.status === 'open';
      if (state.tab === 'full') return item.status === 'full';
      if (state.tab === 'owned') return item.owned_by_me === true;
      if (state.tab === 'helped') return item.helped_by_me === true;
      return true;
    });

    const kindCounts = { all: tabBase.length, activity: 0, download: 0 };
    for (const item of tabBase) kindCounts[item.kind] += 1;

    const visible = tabBase
      .filter((item) => state.kind === 'all' || item.kind === state.kind)
      .slice()
      .sort((a, b) => {
        if (state.tab === 'all' || state.tab === 'helped') {
          const fullDiff = Number(a.status === 'full') - Number(b.status === 'full');
          if (fullDiff !== 0) return fullDiff;
        }
        return b.created_at - a.created_at || String(b.id).localeCompare(String(a.id));
      });

    return { counts, kindCounts, visible, openCount: counts.open };
  }

  function remainingSum(list) {
    return list.reduce((total, item) => total + Math.max(0, Number(item.slots_remaining) || 0), 0);
  }

  function summaryFor(view) {
    if (!state.loaded) return state.loadError ? '無法載入互點清單' : '正在載入互點清單…';
    if (isEventEnded()) {
      return view.visible.length > 0
        ? `活動已結束・目前顯示 ${view.visible.length} 則邀請`
        : '活動已結束，目前沒有符合條件的邀請';
    }
    if (state.invites.length === 0) return '目前還沒有人張貼邀請';
    if (view.visible.length === 0) {
      if (state.tab === 'owned') return '還沒有你張貼的邀請';
      if (state.tab === 'helped') return '還沒有你回報過的助力';
      if (state.tab === 'full') return '目前沒有已額滿的邀請';
      if (state.tab === 'open') {
        return state.invites.some((item) => item.status === 'open')
          ? '目前沒有符合條件的邀請'
          : '目前沒有需要助力的邀請';
      }
      return '目前沒有符合條件的邀請';
    }
    const kindPrefix = state.kind === 'download' ? '下載助力・' : state.kind === 'activity' ? '活動助力・' : '';
    if (state.tab === 'open') {
      return `${kindPrefix}需要助力 ${view.visible.length} 則・尚缺 ${remainingSum(view.visible)} 次`;
    }
    if (state.tab === 'full') return `${kindPrefix}已額滿 ${view.visible.length} 則`;
    if (state.tab === 'owned') return `${kindPrefix}我張貼的 ${view.visible.length} 則`;
    if (state.tab === 'helped') return `${kindPrefix}我回報過的 ${view.visible.length} 則`;
    return `${kindPrefix}共 ${view.visible.length} 則邀請・尚缺 ${remainingSum(view.visible.filter((item) => item.status === 'open'))} 次`;
  }

  // -------------------------------------------------------------------------
  // 渲染：英雄摘要、額度、篩選
  // -------------------------------------------------------------------------

  function updateHeroSummary() {
    if (!state.loaded) return;
    if (isEventEnded()) {
      els.heroSummary.textContent = `活動已結束・共 ${state.invites.length} 則邀請`;
      return;
    }
    const open = state.invites.filter((item) => item.status === 'open');
    els.heroSummary.textContent =
      open.length > 0
        ? `${open.length} 則需要助力・尚缺 ${remainingSum(open)} 次`
        : '目前沒有需要助力的邀請';
  }

  function updateCountdown() {
    let text = '活動倒數計算中…';
    if (state.event) {
      if (isEventEnded()) {
        text = '活動已結束';
        if (state.event.ended !== true && Date.now() - lastEndKick > 3000) {
          lastEndKick = Date.now();
          loadInvites({ silent: true });
        }
      } else {
        const diff = Math.max(0, Number(state.event.ends_at) - now());
        const totalMinutes = Math.floor(diff / 60000);
        const days = Math.floor(totalMinutes / 1440);
        const hours = Math.floor((totalMinutes % 1440) / 60);
        const minutes = totalMinutes % 60;
        if (days > 0) text = `活動倒數 ${days} 天 ${hours} 小時`;
        else if (hours > 0) text = `活動倒數 ${hours} 小時 ${minutes} 分`;
        else text = `活動倒數 ${Math.max(1, minutes)} 分鐘`;
      }
    }
    if (els.eventCountdown.textContent !== text) els.eventCountdown.textContent = text;
  }

  function renderTabs(view) {
    for (const tab of $$('.invite-tab')) {
      const key = tab.dataset.inviteTab;
      tab.setAttribute('aria-pressed', String(key === state.tab));
      const countEl = $('[data-invite-count]', tab);
      if (countEl) countEl.textContent = String(view.counts[key] ?? 0);
    }
    for (const chip of $$('.invite-kind-chip')) {
      chip.setAttribute('aria-pressed', String(chip.dataset.inviteKind === state.kind));
    }
  }

  function pipsHtml(used, limit) {
    const safeLimit = Math.max(0, Number(limit) || 0);
    const safeUsed = Math.min(safeLimit, Math.max(0, Number(used) || 0));
    return Array.from(
      { length: safeLimit },
      (_, index) => `<i${index < safeUsed ? ' class="is-used"' : ''}></i>`
    ).join('');
  }

  function renderQuota() {
    const helper = state.helper;
    if (!helper) return;

    const activityUsed = Number(helper.activity_used) || 0;
    const activityLimit = Number(helper.activity_limit) || 8;
    const activityRemaining = Math.max(0, activityLimit - activityUsed);
    const downloadUsed = Number(helper.download_used) || 0;
    const downloadLimit = Number(helper.download_limit) || 1;
    const downloadRemaining = Math.max(0, downloadLimit - downloadUsed);
    const ended = isEventEnded();

    els.quotaContent.innerHTML = `
      <div class="quota-row">
        <div class="quota-head"><span>活動助力</span><strong>${activityUsed} <small>/ ${activityLimit}</small></strong></div>
        <div class="quota-pips" aria-hidden="true">${pipsHtml(activityUsed, activityLimit)}</div>
        <span class="quota-remaining${activityRemaining === 0 ? ' is-empty' : ''}">${
          ended
            ? '活動已結束'
            : activityRemaining > 0
              ? `還可幫 ${activityRemaining} 人助力`
              : '活動助力額度已用完'
        }</span>
      </div>
      <div class="quota-row is-download">
        <div class="quota-head"><span>下載助力</span><strong>${downloadUsed} <small>/ ${downloadLimit}</small></strong></div>
        <div class="quota-pips" aria-hidden="true">${pipsHtml(downloadUsed, downloadLimit)}</div>
        <span class="quota-remaining${downloadRemaining === 0 ? ' is-empty' : ''}">${
          ended
            ? '活動已結束'
            : downloadRemaining > 0
              ? `還可幫 ${downloadRemaining} 人下載`
              : '下載額度已用完'
        }</span>
      </div>`;

    els.inviteInlineQuota.textContent = ended
      ? '活動已結束，僅供檢視'
      : `我的額度：活動還可幫 ${activityRemaining} 次・下載${
          downloadRemaining > 0 ? `還可幫 ${downloadRemaining} 人` : '已用完'
        }`;
  }

  // -------------------------------------------------------------------------
  // 渲染：邀請卡片
  // -------------------------------------------------------------------------

  function renderInviteCard(item) {
    const kind = item.kind === 'download' ? 'download' : 'activity';
    const total = Math.max(1, Number(item.slots_total) || 1);
    const filled = Math.min(total, Math.max(0, Number(item.slots_filled) || 0));
    const remaining = Math.max(0, total - filled);
    const isFull = item.status === 'full' || remaining === 0;
    const isOwned = item.owned_by_me === true;
    const isHelped = item.helped_by_me === true;
    const busy = state.busyIds.has(item.id);
    const opened = state.opened.has(item.id);
    const ended = isEventEnded();
    const id = esc(item.id);
    const code = String(item.invite_code || '');
    const downloadCode = item.download_code ? String(item.download_code) : '';
    const title = kind === 'download' ? '邀請好友下載《藍色星原：旅謠》' : '邀請好友助力活動';
    const ownerName = String(item.nickname || '').trim() || '匿名星臨者';
    const pips = Array.from(
      { length: total },
      (_, index) => `<i class="invite-pip${index < filled ? ' is-filled' : ''}"></i>`
    ).join('');
    const kindIcon = kind === 'download' ? 'i-download' : 'i-users';
    const kindLabel = kind === 'download' ? '下載助力' : '活動助力';
    const activityLimit = Number(state.event?.helper_activity_limit) || 8;
    const downloadLimit = Number(state.event?.helper_download_limit) || 1;
    const capText =
      kind === 'download'
        ? `下載助力：每位玩家只能幫 ${downloadLimit} 人下載（同時計入活動助力）`
        : `活動助力：每位玩家最多可幫 ${activityLimit} 位好友`;

    const statusBits = [];
    if (isOwned) statusBits.push('<span class="invite-state-pill is-owned">你的邀請</span>');
    if (isHelped) {
      statusBits.push(
        '<span class="invite-state-pill is-helped"><svg aria-hidden="true"><use href="#i-check"></use></svg>已回報</span>'
      );
    }
    if (isFull) {
      statusBits.push('<span class="invite-state-pill is-full">已額滿</span>');
    } else if (ended) {
      statusBits.push('<span class="invite-state-pill is-ended">活動已結束</span>');
    } else if (!isHelped) {
      statusBits.push(`<span class="invite-state-pill is-open">還缺 ${remaining} 次</span>`);
    }

    const noteHtml = item.note ? `<p class="invite-note">${esc(item.note)}</p>` : '';
    const codeText =
      kind === 'download' && downloadCode
        ? `邀請碼 ${code}・下載碼 ${downloadCode}`
        : `邀請碼 ${code}`;

    let actionsHtml;
    if (isOwned) {
      actionsHtml = `
        <div class="invite-actions">
          <div class="invite-owner-actions">
            <button class="invite-btn invite-btn-soft" type="button" data-invite-action="copy" data-id="${id}"${busy ? ' disabled' : ''}>
              <svg aria-hidden="true"><use href="#i-copy"></use></svg><span>${busy ? '處理中…' : '複製連結'}</span>
            </button>
            <button class="invite-delete-btn" type="button" data-invite-action="delete" data-id="${id}" aria-label="刪除你的邀請"${busy ? ' disabled' : ''}>
              <svg aria-hidden="true"><use href="#i-trash"></use></svg><span>刪除</span>
            </button>
          </div>
          <span class="invite-action-hint">${
            isFull ? '已額滿，謝謝幫忙的星臨者' : ended ? '活動已結束' : `目前還缺 ${remaining} 次`
          }</span>
        </div>`;
    } else if (isHelped) {
      actionsHtml = `
        <div class="invite-actions">
          <span class="invite-done-pill"><svg aria-hidden="true"><use href="#i-check"></use></svg>已回報助力</span>
          <span class="invite-action-hint">謝謝你的熱心</span>
        </div>`;
    } else if (isFull) {
      actionsHtml = `
        <div class="invite-actions">
          <span class="invite-done-pill is-muted">已額滿</span>
          <span class="invite-action-hint">謝謝大家幫忙</span>
        </div>`;
    } else if (ended) {
      actionsHtml = `
        <div class="invite-actions">
          <span class="invite-done-pill is-muted">活動已結束</span>
          <span class="invite-action-hint">僅供檢視</span>
        </div>`;
    } else {
      const goLabel = kind === 'download' ? '前往下載' : '前往助力';
      const hintText = opened ? '完成後再按「我已助力」回報' : '先前往活動頁完成，再回來回報';
      actionsHtml = `
        <div class="invite-actions">
          <a class="invite-btn invite-btn-go" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer" data-invite-go="${id}" aria-label="${goLabel}（會開啟官方活動頁）">
            <span>${goLabel}</span><svg aria-hidden="true"><use href="#i-external"></use></svg>
          </a>
          <button class="invite-btn invite-btn-report" type="button" data-invite-action="help" data-id="${id}"${opened && !busy ? '' : ' disabled'}>
            ${busy ? '回報中…' : '我已助力'}
          </button>
          <span class="invite-action-hint">${hintText}</span>
        </div>`;
    }

    return `
      <article class="invite-card${isFull ? ' is-full' : ' is-open'}${isHelped ? ' is-helped' : ''}" data-id="${id}" data-kind="${kind}" data-owned="${isOwned}" data-status="${isFull ? 'full' : 'open'}">
        <div class="invite-card-body">
          <div class="invite-card-top">
            <span class="invite-kind-pill is-${kind}"><svg aria-hidden="true"><use href="#${kindIcon}"></use></svg>${kindLabel}</span>
            ${statusBits.join('')}
          </div>
          <h3 class="invite-card-title">${title}</h3>
          <div class="invite-owner">
            <span>由 <strong>${esc(ownerName)}</strong> 張貼</span>
            <span class="invite-owner-code">${esc(codeText)}</span>
          </div>
          ${noteHtml}
          <div class="invite-progress-row">
            <span class="invite-pips" aria-hidden="true">${pips}</span>
            <span class="invite-progress-text">已助力 <b>${filled}</b> / ${total}${
              isFull ? '・已額滿' : `・還缺 ${remaining} 次`
            }</span>
          </div>
          <span class="invite-cap">${capText}</span>
          <div class="invite-meta">
            <span data-reltime="${item.created_at}" data-reltime-verb="張貼">${esc(
              timePhrase(item.created_at, now(), '張貼')
            )}</span>
            ${kind === 'download' ? '<span>・</span><span>需透過連結下載並完成安裝才算助力</span>' : ''}
          </div>
        </div>
        ${actionsHtml}
      </article>`;
  }

  function emptyStateHtml(view) {
    if (!state.loaded && state.loadError) {
      return `
        <div class="invite-empty is-error">
          <span class="invite-empty-icon" aria-hidden="true"><svg><use href="#i-alert"></use></svg></span>
          <h3>互點清單暫時連不上</h3>
          <p>${esc(state.loadError)}</p>
          <div class="invite-empty-actions">
            <button class="invite-btn invite-btn-report" type="button" data-invite-action="retry">
              <svg aria-hidden="true"><use href="#i-refresh"></use></svg><span>重新連線</span>
            </button>
          </div>
        </div>`;
    }

    if (isEventEnded()) {
      return `
        <div class="invite-empty">
          <span class="invite-empty-icon" aria-hidden="true"><svg><use href="#i-clock"></use></svg></span>
          <h3>活動已經結束了</h3>
          <p>《藍色星原：旅謠》集結，勇闖奇波巢穴已於 2026/12/31 12:00 結束，目前僅保留貼文供檢視。</p>
        </div>`;
    }

    if (state.tab === 'owned') {
      return `
        <div class="invite-empty">
          <span class="invite-empty-icon" aria-hidden="true"><svg><use href="#i-link"></use></svg></span>
          <h3>你還沒有張貼邀請</h3>
          <p>把你的邀請連結貼上來，其他星臨者就能幫你助力；記得先選好需要幾次。</p>
          <div class="invite-empty-actions">
            <a class="invite-btn invite-btn-go" href="#inviteForm"><svg aria-hidden="true"><use href="#i-plus"></use></svg><span>去張貼邀請連結</span></a>
          </div>
        </div>`;
    }

    if (state.tab === 'helped') {
      return `
        <div class="invite-empty">
          <span class="invite-empty-icon" aria-hidden="true"><svg><use href="#i-users"></use></svg></span>
          <h3>還沒有回報過助力</h3>
          <p>從「需要助力」清單挑一則，完成後記得回來按「我已助力」。</p>
          <div class="invite-empty-actions">
            <button class="invite-btn invite-btn-report" type="button" data-invite-action="show-open">
              <svg aria-hidden="true"><use href="#i-arrow-right"></use></svg><span>看需要助力的邀請</span>
            </button>
          </div>
        </div>`;
    }

    if (state.tab === 'full') {
      return `
        <div class="invite-empty">
          <span class="invite-empty-icon" aria-hidden="true"><svg><use href="#i-check-circle"></use></svg></span>
          <h3>目前沒有已額滿的邀請</h3>
          <p>已額滿的邀請會集中在這裡，方便你查看之前幫過的對象。</p>
        </div>`;
    }

    if (state.tab === 'open' && state.kind !== 'all') {
      const other = state.kind === 'download' ? '活動助力' : '下載助力';
      return `
        <div class="invite-empty">
          <span class="invite-empty-icon" aria-hidden="true"><svg><use href="#i-users"></use></svg></span>
          <h3>目前沒有「${state.kind === 'download' ? '下載助力' : '活動助力'}」的需求</h3>
          <p>這類邀請目前都額滿或還沒有人張貼，可以先看看${other}。</p>
          <div class="invite-empty-actions">
            <button class="invite-btn invite-btn-report" type="button" data-invite-action="clear-kind">
              <svg aria-hidden="true"><use href="#i-arrow-right"></use></svg><span>看全部類型</span>
            </button>
          </div>
        </div>`;
    }

    const hasAnyOpen = state.invites.some((item) => item.status === 'open');
    if (state.tab === 'open' && view.counts.open === 0 && hasAnyOpen) {
      return `
        <div class="invite-empty">
          <span class="invite-empty-icon" aria-hidden="true"><svg><use href="#i-users"></use></svg></span>
          <h3>目前沒有需要助力的邀請</h3>
          <p>這一類型的邀請都已額滿，切換到「全部」或「已額滿」看看其他貼文。</p>
          <div class="invite-empty-actions">
            <button class="invite-btn invite-btn-report" type="button" data-invite-action="show-all">
              <svg aria-hidden="true"><use href="#i-arrow-right"></use></svg><span>看全部邀請</span>
            </button>
          </div>
        </div>`;
    }

    return `
      <div class="invite-empty">
        <span class="invite-empty-icon" aria-hidden="true"><svg><use href="#i-sparkles"></use></svg></span>
        <h3>${state.tab === 'open' ? '目前沒有需要助力的邀請' : '這個條件下沒有邀請'}</h3>
        <p>${
          state.tab === 'open'
            ? '成為第一個張貼的人吧！貼上邀請連結，讓其他星臨者幫你助力。'
            : '換個篩選條件，或直接張貼你的邀請連結。'
        }</p>
        <div class="invite-empty-actions">
          <a class="invite-btn invite-btn-go" href="#inviteForm"><svg aria-hidden="true"><use href="#i-plus"></use></svg><span>張貼我的邀請連結</span></a>
          ${
            state.kind !== 'all' || state.tab !== 'open'
              ? '<button class="invite-btn invite-btn-soft" type="button" data-invite-action="reset-filters">看全部邀請</button>'
              : ''
          }
        </div>
      </div>`;
  }

  function renderList(view) {
    const active = document.activeElement;
    let focusInfo = null;
    if (active && active !== document.body && els.inviteList.contains(active) && active.dataset.inviteAction) {
      const activeCard = active.closest('.invite-card');
      focusInfo = {
        id: activeCard ? activeCard.dataset.id : null,
        action: active.dataset.inviteAction,
      };
    }

    if (!state.loaded && !state.loadError) {
      // 保留初始骨架畫面
      if (!els.inviteList.querySelector('.invite-skeleton')) {
        els.inviteList.innerHTML = `
          <div class="invite-skeleton" aria-hidden="true">
            <div class="invite-skeleton-card"><span class="sk sk-line short"></span><span class="sk sk-line"></span><span class="sk sk-line"></span><span class="sk sk-line short"></span></div>
            <div class="invite-skeleton-card"><span class="sk sk-line short"></span><span class="sk sk-line"></span><span class="sk sk-line"></span><span class="sk sk-line short"></span></div>
          </div>`;
      }
      return;
    }

    if (!state.loaded || view.visible.length === 0) {
      els.inviteList.innerHTML = emptyStateHtml(view);
      return;
    }

    els.inviteList.innerHTML = `<div class="invite-list">${view.visible
      .map(renderInviteCard)
      .join('')}</div>`;

    if (state.freshId) {
      const fresh = els.inviteList.querySelector(`.invite-card[data-id="${state.freshId}"]`);
      if (fresh) fresh.classList.add('is-fresh');
    }

    if (focusInfo) {
      let target = null;
      if (focusInfo.id) {
        target = els.inviteList.querySelector(
          `.invite-card[data-id="${focusInfo.id}"] [data-invite-action="${focusInfo.action}"]`
        );
      }
      if (!target && focusInfo.action === 'retry') {
        target = els.inviteList.querySelector('[data-invite-action="retry"]');
      }
      if (target && !target.disabled) target.focus({ preventScroll: true });
    }
  }

  function makeRenderKey() {
    return JSON.stringify({
      loaded: state.loaded,
      loadError: state.loadError,
      tab: state.tab,
      kind: state.kind,
      busy: Array.from(state.busyIds).sort(),
      opened: Array.from(state.opened).sort(),
      helper: state.helper,
      event: state.event,
      invites: state.invites.map((item) => [
        item.id,
        item.kind,
        item.invite_code,
        item.download_code,
        item.nickname,
        item.note,
        item.slots_total,
        item.slots_filled,
        item.slots_remaining,
        item.status,
        item.created_at,
        item.owned_by_me,
        item.helped_by_me,
      ]),
    });
  }

  function renderAll(force = false) {
    const view = buildView();
    const key = makeRenderKey();
    if (!force && key === state.lastRenderedKey) return;
    state.lastRenderedKey = key;

    renderTabs(view);
    updateHeroSummary();
    renderQuota();
    renderList(view);
    els.inviteResultSummary.textContent = summaryFor(view);
  }

  // -------------------------------------------------------------------------
  // Toast、確認視窗、剪貼簿
  // -------------------------------------------------------------------------

  function showToast(message, tone = 'info') {
    els.toastStack.replaceChildren();
    const toast = document.createElement('div');
    toast.className = `toast is-${tone}`;
    toast.setAttribute('role', tone === 'error' ? 'alert' : 'status');
    const iconId = tone === 'success' ? 'i-check-circle' : tone === 'error' ? 'i-alert' : 'i-info';
    toast.innerHTML = `<svg aria-hidden="true"><use href="#${iconId}"></use></svg><span></span>`;
    $('span', toast).textContent = message;
    els.toastStack.appendChild(toast);
    window.requestAnimationFrame(() => toast.classList.add('is-visible'));
    window.setTimeout(
      () => {
        toast.classList.remove('is-visible');
        window.setTimeout(() => toast.remove(), 280);
      },
      tone === 'error' ? 4300 : 3200
    );
  }

  function syncModalLock() {
    document.documentElement.classList.toggle(
      'modal-open',
      Boolean(document.querySelector('dialog[open]'))
    );
  }

  function confirmAction({ title, message, confirmLabel, cancelLabel, tone = 'success' }) {
    return new Promise((resolve) => {
      if (confirmResolver) {
        const previous = confirmResolver;
        confirmResolver = null;
        previous(false);
        if (els.confirmDialog.open) els.confirmDialog.close();
      }
      const danger = tone === 'danger';
      els.confirmIcon.className = `confirm-icon ${danger ? 'is-danger' : 'is-success'}`;
      els.confirmIcon.innerHTML = `<svg aria-hidden="true"><use href="#${
        danger ? 'i-trash' : 'i-check-circle'
      }"></use></svg>`;
      els.confirmTitle.textContent = title;
      els.confirmMessage.textContent = message;
      els.confirmOk.textContent = confirmLabel;
      els.confirmOk.className = `btn ${danger ? 'btn-danger' : 'btn-teal'}`;
      els.confirmOk.disabled = false;
      els.confirmCancel.textContent = cancelLabel;
      els.confirmCancel.disabled = false;
      confirmResolver = resolve;
      els.confirmDialog.showModal();
      document.documentElement.classList.add('modal-open');
      els.confirmCancel.focus({ preventScroll: true });
    });
  }

  function settleConfirm(result) {
    const resolve = confirmResolver;
    confirmResolver = null;
    if (els.confirmDialog.open) els.confirmDialog.close();
    syncModalLock();
    if (resolve) resolve(result);
  }

  async function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      try {
        await navigator.clipboard.writeText(text);
        return true;
      } catch {
        /* 繼續嘗試後備方案 */
      }
    }
    const textarea = document.createElement('textarea');
    textarea.value = text;
    textarea.setAttribute('readonly', '');
    textarea.className = 'clipboard-helper';
    document.body.appendChild(textarea);
    let copied = false;
    try {
      textarea.focus({ preventScroll: true });
      textarea.select();
      textarea.setSelectionRange(0, text.length);
      copied = document.execCommand('copy');
    } catch {
      copied = false;
    }
    textarea.remove();
    return copied;
  }

  // -------------------------------------------------------------------------
  // 表單
  // -------------------------------------------------------------------------

  function populateSlots(max, selected) {
    const value = Math.min(max, Math.max(1, Number(selected) || max));
    let html = '';
    for (let i = max; i >= 1; i -= 1) {
      html += `<option value="${i}"${i === value ? ' selected' : ''}>${i} 次</option>`;
    }
    els.inviteSlots.innerHTML = html;
    els.inviteSlots.value = String(value);
  }

  function updateDetection() {
    const result = detectInviteLink(els.inviteLinkInput.value);
    if (result === null) {
      els.inviteDetect.dataset.kind = 'idle';
      els.inviteDetectText.textContent = '貼上後會自動判斷連結類型';
    } else if (!result.valid) {
      els.inviteDetect.dataset.kind = 'invalid';
      els.inviteDetectText.textContent = result.reason;
    } else if (result.kind === 'download') {
      els.inviteDetect.dataset.kind = 'download';
      els.inviteDetectText.textContent = `偵測到「下載助力」・邀請碼 ${result.inviteCode}／下載碼 ${result.downloadCode}`;
    } else {
      els.inviteDetect.dataset.kind = 'activity';
      els.inviteDetectText.textContent = `偵測到「活動助力」・邀請碼 ${result.inviteCode}`;
    }

    const nextKind = result && result.valid ? result.kind : 'activity';
    if (nextKind !== state.detectedKind) {
      state.detectedKind = nextKind;
      const max = nextKind === 'download' ? 3 : 6;
      populateSlots(max, max);
      els.inviteSlotsHint.textContent =
        nextKind === 'download'
          ? '下載助力最多可累積 3 次；下載也會同時計入活動助力。'
          : '活動助力最多可累積 6 次。';
    }
  }

  function updateCharCounts() {
    els.nicknameCount.textContent = String(els.inviteNickname.value.length);
    els.inviteNoteCount.textContent = String(els.inviteNote.value.length);
  }

  function clearFormError() {
    els.inviteFormError.hidden = true;
    els.inviteFormError.textContent = '';
  }

  function clearInvalid(field) {
    if (field) field.removeAttribute('aria-invalid');
  }

  function showFormError(message, field = null) {
    els.inviteFormError.textContent = message;
    els.inviteFormError.hidden = false;
    if (field) {
      field.setAttribute('aria-invalid', 'true');
      field.focus({ preventScroll: false });
    }
    if (typeof els.inviteFormError.scrollIntoView === 'function') {
      els.inviteFormError.scrollIntoView({ block: 'nearest' });
    }
  }

  function setPosting(posting) {
    state.posting = posting;
    els.inviteSubmit.disabled = posting;
    els.inviteSubmit.classList.toggle('is-loading', posting);
    const label = $('.invite-btn-label', els.inviteSubmit);
    if (label) label.textContent = posting ? '張貼中…' : '張貼邀請連結';
  }

  function resetFormAfterPost() {
    els.inviteForm.reset();
    state.detectedKind = 'activity';
    populateSlots(6, 6);
    els.inviteDetect.dataset.kind = 'idle';
    els.inviteDetectText.textContent = '貼上後會自動判斷連結類型';
    els.inviteSlotsHint.textContent = '活動助力最多可累積 6 次。';
    updateCharCounts();
    clearFormError();
    clearInvalid(els.inviteLinkInput);
    clearInvalid(els.inviteNickname);
    clearInvalid(els.inviteNote);
    clearInvalid(els.inviteSlots);
  }

  async function handleFormSubmit(event) {
    event.preventDefault();
    if (state.posting) return;

    clearFormError();
    clearInvalid(els.inviteLinkInput);
    clearInvalid(els.inviteSlots);

    const link = els.inviteLinkInput.value.trim();
    const nickname = els.inviteNickname.value.trim();
    const note = els.inviteNote.value.trim();
    const slots = Number(els.inviteSlots.value);

    if (!link) {
      showFormError('請貼上《藍色星原：旅謠》的邀請連結。', els.inviteLinkInput);
      return;
    }
    const detected = detectInviteLink(link);
    if (!detected || detected.valid !== true) {
      showFormError(detected ? detected.reason : '請貼上有效的邀請連結。', els.inviteLinkInput);
      return;
    }
    const maxSlots = state.event
      ? detected.kind === 'download'
        ? Number(state.event.download_slots_max)
        : Number(state.event.activity_slots_max)
      : detected.kind === 'download'
        ? 3
        : 6;
    if (!Number.isInteger(slots) || slots < 1 || slots > maxSlots) {
      showFormError(`需要助力次數需介於 1 到 ${maxSlots} 次。`, els.inviteSlots);
      return;
    }
    if (isEventEnded()) {
      showFormError('活動已結束，無法再張貼邀請連結。');
      return;
    }

    setPosting(true);
    try {
      const data = await api('/api/invites', {
        method: 'POST',
        body: { link, nickname, note, slots },
      });
      if (!data.invite || !data.state) {
        throw new RequestError('伺服器回應格式不正確，請再試一次。');
      }
      const createdId = data.invite.id;
      resetFormAfterPost();
      setPosting(false);

      state.tab = 'open';
      state.kind = 'all';
      state.freshId = createdId;
      applyState(data.state, { force: true });
      revealFreshCard(createdId);
      showToast('已張貼！你的邀請已加入互點清單。', 'success');
      loadInvites({ silent: true });
    } catch (error) {
      setPosting(false);
      showFormError(error instanceof RequestError ? error.message : '張貼失敗，請稍後再試。');
      if (error instanceof RequestError && (error.status === 409 || error.status === 410)) {
        loadInvites({ silent: true });
      }
    }
  }

  function revealFreshCard(cardId) {
    window.clearTimeout(freshTimer);
    const card = els.inviteList.querySelector(`.invite-card[data-id="${cardId}"]`);
    if (card) {
      card.classList.add('is-fresh');
      const reduceMotion =
        window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      card.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth', block: 'nearest' });
    }
    freshTimer = window.setTimeout(() => {
      if (state.freshId === cardId) state.freshId = null;
      const current = els.inviteList.querySelector(`.invite-card[data-id="${cardId}"]`);
      if (current) current.classList.remove('is-fresh');
    }, 2000);
  }

  // -------------------------------------------------------------------------
  // 卡片操作
  // -------------------------------------------------------------------------

  function markOpened(cardId) {
    if (!cardId || state.opened.has(cardId)) return;
    state.opened.add(cardId);
    saveOpened();
    // 直接更新目前卡片上的「我已助力」按鈕，避免中斷連結開新分頁的預設行為。
    const card = els.inviteList.querySelector(`.invite-card[data-id="${cardId}"]`);
    if (!card) return;
    const report = card.querySelector('[data-invite-action="help"]');
    if (report) report.disabled = false;
    const hint = card.querySelector('.invite-action-hint');
    if (hint) hint.textContent = '完成後再按「我已助力」回報';
  }

  async function handleHelp(cardId) {
    if (!cardId || state.busyIds.has(cardId)) return;
    const card = state.invites.find((item) => item.id === cardId);
    if (!card) {
      showToast('這則邀請已經不存在，正在重新整理。', 'info');
      loadInvites({ silent: true });
      return;
    }
    if (!state.opened.has(cardId)) {
      showToast('請先按「前往助力」到活動頁完成，再回來回報。', 'info');
      return;
    }
    if (isEventEnded()) {
      showToast('活動已結束，無法再回報助力。', 'info');
      loadInvites({ silent: true });
      return;
    }

    const isDownload = card.kind === 'download';
    const confirmed = await confirmAction({
      title: isDownload ? '已完成下載動作了嗎？' : '已經完成活動助力了嗎？',
      message: isDownload
        ? '請確認你已透過對方的下載邀請連結完成下載／安裝，並在活動頁完成下載助力。回報後會扣抵你的下載額度 1 次（同時計入活動助力額度），且無法取消。'
        : '請確認你已登入 JIMI 帳號，並透過對方的邀請連結完成活動助力。回報後會扣抵你的活動助力額度 1 次，且無法取消。',
      confirmLabel: '我已助力，回報',
      cancelLabel: '先不要',
      tone: 'success',
    });
    if (!confirmed || state.busyIds.has(cardId)) return;

    state.busyIds.add(cardId);
    renderAll();
    try {
      const data = await api(`/api/invites/${cardId}/help`, { method: 'POST', body: {} });
      if (!data.state) throw new RequestError('伺服器回應格式不正確，請再試一次。');
      syncClock(data.state.server_now);
      state.busyIds.delete(cardId);
      applyState(data.state);
      showToast(
        data.bonus_activity_applied
          ? '已回報助力！對方若有張貼活動助力，也已一併計入。'
          : '已回報助力，謝謝你！',
        'success'
      );
      loadInvites({ silent: true });
    } catch (error) {
      state.busyIds.delete(cardId);
      renderAll();
      showToast(error instanceof RequestError ? error.message : '回報失敗，請再試一次。', 'error');
      loadInvites({ silent: true });
    }
  }

  async function handleCopyOwnLink(cardId, button) {
    const card = state.invites.find((item) => item.id === cardId);
    if (!card) return;
    const copied = await copyText(card.url);
    if (!copied) {
      showToast('瀏覽器不允許自動複製，請手動選取連結複製。', 'error');
      return;
    }
    showToast('已複製你的邀請連結，快分享給其他星臨者吧！', 'success');
    if (button && button.isConnected) {
      const original = button.innerHTML;
      button.innerHTML = `<svg aria-hidden="true"><use href="#i-check"></use></svg><span>已複製</span>`;
      window.clearTimeout(button._copyTimer);
      button._copyTimer = window.setTimeout(() => {
        if (button.isConnected) button.innerHTML = original;
      }, 1700);
    }
  }

  async function handleDelete(cardId) {
    if (!cardId || state.busyIds.has(cardId)) return;
    const confirmed = await confirmAction({
      title: '要刪除這則邀請嗎？',
      message: '刪除後，其他玩家就看不到你的邀請連結，也無法再幫你助力；已收到的助力紀錄不會退還。',
      confirmLabel: '刪除邀請',
      cancelLabel: '保留',
      tone: 'danger',
    });
    if (!confirmed || state.busyIds.has(cardId)) return;

    state.busyIds.add(cardId);
    renderAll();
    try {
      const data = await api(`/api/invites/${cardId}`, { method: 'DELETE' });
      if (!data.state) throw new RequestError('伺服器回應格式不正確，請再試一次。');
      syncClock(data.state.server_now);
      state.busyIds.delete(cardId);
      applyState(data.state);
      showToast('已刪除這則邀請。', 'success');
      loadInvites({ silent: true });
    } catch (error) {
      state.busyIds.delete(cardId);
      renderAll();
      showToast(error instanceof RequestError ? error.message : '刪除失敗，請再試一次。', 'error');
      loadInvites({ silent: true });
    }
  }

  function focusFormSoon() {
    const reduceMotion =
      window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const formCard = $('#inviteForm');
    if (formCard) {
      formCard.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth', block: 'center' });
    }
    window.setTimeout(
      () => els.inviteLinkInput.focus({ preventScroll: true }),
      reduceMotion ? 0 : 420
    );
  }

  function fire(promise) {
    if (promise && typeof promise.catch === 'function') {
      promise.catch((error) => {
        console.error(error);
        showToast('操作失敗，請再試一次。', 'error');
      });
    }
  }

  // -------------------------------------------------------------------------
  // 時鐘
  // -------------------------------------------------------------------------

  function tick() {
    updateCountdown();
    const current = now();
    for (const el of $$('[data-reltime]', els.inviteList)) {
      const ts = Number(el.dataset.reltime);
      if (!Number.isFinite(ts)) continue;
      const text = timePhrase(ts, current, el.dataset.reltimeVerb || '');
      if (el.textContent !== text) el.textContent = text;
    }
  }

  // -------------------------------------------------------------------------
  // 事件綁定
  // -------------------------------------------------------------------------

  function bindEvents() {
    els.jumpToForm.addEventListener('click', (event) => {
      event.preventDefault();
      focusFormSoon();
    });

    els.inviteForm.addEventListener('submit', (event) => {
      fire(handleFormSubmit(event));
    });

    els.inviteLinkInput.addEventListener('input', () => {
      clearInvalid(els.inviteLinkInput);
      clearFormError();
      updateDetection();
    });
    els.inviteNickname.addEventListener('input', () => {
      clearInvalid(els.inviteNickname);
      clearFormError();
      updateCharCounts();
    });
    els.inviteNote.addEventListener('input', () => {
      clearInvalid(els.inviteNote);
      clearFormError();
      updateCharCounts();
    });
    els.inviteSlots.addEventListener('change', () => {
      clearInvalid(els.inviteSlots);
      clearFormError();
    });

    for (const tab of $$('.invite-tab')) {
      tab.addEventListener('click', () => {
        const next = tab.dataset.inviteTab;
        if (!next || next === state.tab) return;
        state.tab = next;
        renderAll();
      });
    }
    for (const chip of $$('.invite-kind-chip')) {
      chip.addEventListener('click', () => {
        const next = chip.dataset.inviteKind;
        if (!next || next === state.kind) return;
        state.kind = next;
        renderAll();
      });
    }

    els.inviteList.addEventListener('click', (event) => {
      const go = event.target.closest('[data-invite-go]');
      if (go) {
        // 不阻止預設行為：讓瀏覽器正常開新分頁前往官方活動頁。
        markOpened(go.dataset.inviteGo);
        return;
      }
      const actionEl = event.target.closest('[data-invite-action]');
      if (!actionEl) return;
      const action = actionEl.dataset.inviteAction;
      if (action === 'help') {
        fire(handleHelp(actionEl.dataset.id));
      } else if (action === 'delete') {
        fire(handleDelete(actionEl.dataset.id));
      } else if (action === 'copy') {
        fire(handleCopyOwnLink(actionEl.dataset.id, actionEl));
      } else if (action === 'retry') {
        fire(handleRetry(actionEl));
      } else if (action === 'show-open') {
        state.tab = 'open';
        state.kind = 'all';
        renderAll();
        els.inviteResultSummary.scrollIntoView({ block: 'nearest' });
      } else if (action === 'show-all') {
        state.tab = 'all';
        state.kind = 'all';
        renderAll();
      } else if (action === 'clear-kind' || action === 'reset-filters') {
        state.kind = 'all';
        if (state.tab !== 'open' && state.tab !== 'all') state.tab = 'all';
        renderAll();
      }
    });

    els.inviteOffline.addEventListener('click', (event) => {
      const retry = event.target.closest('[data-invite-action="retry"]');
      if (retry) fire(handleRetry(retry));
    });

    els.confirmOk.addEventListener('click', () => settleConfirm(true));
    els.confirmCancel.addEventListener('click', () => settleConfirm(false));
    els.confirmDialog.addEventListener('cancel', (event) => {
      event.preventDefault();
      settleConfirm(false);
    });
    els.confirmDialog.addEventListener('click', (event) => {
      if (event.target === els.confirmDialog) settleConfirm(false);
    });
    els.confirmDialog.addEventListener('close', syncModalLock);

    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible') loadInvites({ silent: true });
    });
    window.addEventListener('online', () => loadInvites({ silent: true }));

    // 其他分頁若更換了瀏覽器識別碼（例如清除網站資料），跟著同步。
    window.addEventListener('storage', (event) => {
      if (event.key === CLIENT_KEY) {
        clientToken = loadClientToken();
        loadInvites({ silent: true });
      }
    });
  }

  // -------------------------------------------------------------------------
  // 啟動
  // -------------------------------------------------------------------------

  function init() {
    updateCharCounts();
    bindEvents();
    window.setInterval(tick, 1000);
    window.setInterval(() => {
      if (document.visibilityState === 'visible') loadInvites({ silent: true });
    }, REFRESH_MS);
    loadInvites({ silent: false });
  }

  init();
})();
