/* 序號小站 — 前端邏輯（無框架、無外部依賴） */
(() => {
  'use strict';

  const CLAIM_KEY = 'codeboard.claims.v1';
  const OWNER_KEY = 'codeboard.owners.v1';
  const REFRESH_MS = 10000;
  const FRESH_MS = 2200;
  const TONE_COUNT = 6;
  const ID_PATTERN = /^[0-9a-f]{12}$/;
  const STATUS_VALUES = ['all', 'available', 'claimed', 'used'];
  const STATUS_RANK = { available: 0, claimed: 1, used: 2 };
  const STATUS_LABELS = { all: '全部', available: '可用', claimed: '使用中', used: '已使用' };
  const EMPTY_TOKENS = '•••• •••• ••••';
  const CATEGORY_VALUES = ['all', 'standard', 'drink', 'retail', 'event'];
  const CATEGORY_ORDER = ['standard', 'drink', 'retail', 'event'];
  const CATEGORY_META = {
    standard: { label: '一般序號', chipLabel: '一般序號', icon: 'i-tag' },
    drink: {
      label: '飲料合作',
      chipLabel: '飲料合作',
      icon: 'i-cup',
      sourceLabel: '飲料／合作品牌',
      placeholder: '例如：泰山冰鎮 × 神魔之塔、7-ELEVEN 杯套',
      hint: '寫上飲料或合作品牌，卡片與搜尋都會顯示，之後更容易被找到。',
    },
    retail: {
      label: '通路合作',
      chipLabel: '通路合作',
      icon: 'i-store',
      sourceLabel: '通路／活動名稱',
      placeholder: '例如：7-ELEVEN 滿額贈、全家集點',
      hint: '寫上通路或活動名稱，卡片與搜尋都會顯示。',
    },
    event: {
      label: '實體活動',
      chipLabel: '實體活動',
      icon: 'i-ticket',
      sourceLabel: '活動／地點',
      placeholder: '例如：巴哈站聚、TGS 展場',
      hint: '寫上活動或地點，卡片與搜尋都會顯示。',
    },
  };

  function normalizeCategory(value) {
    return CATEGORY_ORDER.includes(value) ? value : 'standard';
  }

  const ESCAPE_MAP = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };

  const SKELETON_HTML = `
    <div class="code-grid skeleton-grid" aria-hidden="true">
      <div class="skeleton-card"><span class="sk sk-badge"></span><span class="sk sk-panel"></span><span class="sk sk-line"></span><span class="sk sk-line short"></span><span class="sk sk-btn"></span></div>
      <div class="skeleton-card"><span class="sk sk-badge"></span><span class="sk sk-panel"></span><span class="sk sk-line short"></span><span class="sk sk-btn"></span></div>
      <div class="skeleton-card"><span class="sk sk-badge"></span><span class="sk sk-panel"></span><span class="sk sk-line"></span><span class="sk sk-btn"></span></div>
      <div class="skeleton-card"><span class="sk sk-badge"></span><span class="sk sk-panel"></span><span class="sk sk-line short"></span><span class="sk sk-btn"></span></div>
    </div>`;

  const TOAST_ICONS = { success: 'i-check-circle', error: 'i-alert', info: 'i-info' };

  const CONFIRM_TONES = {
    success: { icon: 'i-check-circle', iconClass: 'is-success', buttonClass: 'btn-teal' },
    warn: { icon: 'i-undo', iconClass: 'is-warn', buttonClass: 'btn-amber' },
    danger: { icon: 'i-trash', iconClass: 'is-danger', buttonClass: 'btn-danger' },
    neutral: { icon: 'i-info', iconClass: 'is-neutral', buttonClass: 'btn-dark' },
  };

  class RequestError extends Error {
    constructor(message, status = 0) {
      super(message);
      this.name = 'RequestError';
      this.status = status;
    }
  }

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

  function esc(value) {
    return String(value ?? '').replace(/[&<>"']/g, (ch) => ESCAPE_MAP[ch]);
  }

  function toneFor(name) {
    let hash = 0;
    for (const ch of String(name || '')) {
      hash = (hash * 31 + ch.codePointAt(0)) >>> 0;
    }
    return hash % TONE_COUNT;
  }

  // -------------------------------------------------------------------------
  // DOM 參照
  // -------------------------------------------------------------------------

  const els = {
    featured: $('#featured'),
    featuredGrid: $('#featuredGrid'),
    featuredUpdated: $('#featuredUpdated'),
    featuredDisclaimer: $('#featuredDisclaimer'),
    featuredFreshness: $('#featuredFreshness'),
    featuredFreshnessText: $('#featuredFreshnessText'),
    featuredFreshAlert: $('#featuredFreshAlert'),
    featuredFreshText: $('#featuredFreshText'),
    featuredLatest: $('#featuredLatest'),
    featuredLatestList: $('#featuredLatestList'),
    boardContent: $('#boardContent'),
    resultSummary: $('#resultSummary'),
    connectionBanner: $('#connectionBanner'),
    connectionText: $('#connectionText'),
    gameBar: $('#gameBar'),
    gameChips: $('#gameChips'),
    typeBar: $('#typeBar'),
    typeChips: $('#typeChips'),
    searchInput: $('#searchInput'),
    searchClear: $('#searchClear'),
    statAvailable: $('#statAvailable'),
    statClaimed: $('#statClaimed'),
    statUsed: $('#statUsed'),
    postDialog: $('#postDialog'),
    postForm: $('#postForm'),
    postSubmit: $('#postSubmit'),
    postError: $('#postError'),
    gameInput: $('#gameInput'),
    codeInput: $('#codeInput'),
    noteInput: $('#noteInput'),
    noteCount: $('#noteCount'),
    sourceField: $('#sourceField'),
    sourceInput: $('#sourceInput'),
    sourceLabel: $('#sourceLabel'),
    sourceLabelText: $('#sourceLabelText'),
    sourceCount: $('#sourceCount'),
    sourceHint: $('#sourceHint'),
    gamePresets: $('#gamePresets'),
    confirmDialog: $('#confirmDialog'),
    confirmIcon: $('#confirmIcon'),
    confirmTitle: $('#confirmTitle'),
    confirmMessage: $('#confirmMessage'),
    confirmOk: $('#confirmOk'),
    confirmCancel: $('#confirmCancel'),
    toastStack: $('#toastStack'),
  };

  // -------------------------------------------------------------------------
  // 狀態
  // -------------------------------------------------------------------------

  const state = {
    codes: [],
    filter: 'all',
    game: 'all',
    category: 'all',
    query: '',
    loaded: false,
    loadError: '',
    clockOffset: 0,
    loadSeq: 0,
    lastRenderedKey: null,
    view: null,
    busyIds: new Set(),
    freshId: null,
    posting: false,
    featuredData: null,
    featuredByGame: new Map(),
    featuredKey: null,
  };

  let freshTimer = null;
  let lastExpiryKick = 0;
  let confirmResolver = null;
  let postReturnFocus = null;

  function sanitizeTokenStore(raw) {
    const clean = {};
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return clean;
    for (const [id, token] of Object.entries(raw)) {
      if (ID_PATTERN.test(id) && typeof token === 'string' && token.length > 0 && token.length <= 256) {
        clean[id] = token;
      }
    }
    return clean;
  }

  function readStore(key) {
    try {
      return sanitizeTokenStore(JSON.parse(localStorage.getItem(key) || '{}'));
    } catch {
      return {};
    }
  }

  function writeStore(key, value) {
    try {
      localStorage.setItem(key, JSON.stringify(value));
    } catch {
      /* 無痕模式或空間不足時仍可繼續使用，只是重新整理後會忘記憑證。 */
    }
  }

  let claims = readStore(CLAIM_KEY);
  let owners = readStore(OWNER_KEY);

  // 從網址還原篩選條件，方便直接分享「鳴潮」等遊戲專區連結。
  (function readInitialParams() {
    const params = new URLSearchParams(window.location.search);
    const status = params.get('status');
    if (STATUS_VALUES.includes(status)) state.filter = status;
    const game = (params.get('game') || '').trim();
    if (game) state.game = game.slice(0, 40);
    const category = params.get('type');
    if (CATEGORY_VALUES.includes(category)) state.category = category;
    const query = (params.get('q') || '').trim();
    if (query) state.query = query.slice(0, 60);
  })();

  function syncUrl() {
    const params = new URLSearchParams();
    if (state.filter !== 'all') params.set('status', state.filter);
    if (state.game !== 'all') params.set('game', state.game);
    if (state.category !== 'all') params.set('type', state.category);
    if (state.query) params.set('q', state.query);
    const queryString = params.toString();
    const next = `${window.location.pathname}${queryString ? `?${queryString}` : ''}${window.location.hash}`;
    try {
      window.history.replaceState(null, '', next);
    } catch {
      /* 少數環境（例如被封鎖的 file://）不允許改網址，忽略即可。 */
    }
  }

  // -------------------------------------------------------------------------
  // 時間工具
  // -------------------------------------------------------------------------

  function now() {
    return Date.now() + state.clockOffset;
  }

  function syncClock(serverNowValue) {
    if (typeof serverNowValue === 'number' && Number.isFinite(serverNowValue)) {
      state.clockOffset = serverNowValue - Date.now();
    }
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

  function formatCountdown(expiresAt, currentMs) {
    const totalSeconds = Math.max(0, Math.ceil((Number(expiresAt) - currentMs) / 1000));
    const minutes = Math.floor(totalSeconds / 60);
    const seconds = totalSeconds % 60;
    return `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`;
  }

  // -------------------------------------------------------------------------
  // API
  // -------------------------------------------------------------------------

  function tokenHeaders() {
    const headers = {};
    if (Object.keys(claims).length > 0) {
      headers['X-Claim-Tokens'] = encodeURIComponent(JSON.stringify(claims));
    }
    if (Object.keys(owners).length > 0) {
      headers['X-Owner-Tokens'] = encodeURIComponent(JSON.stringify(owners));
    }
    return headers;
  }

  async function api(path, { method = 'GET', body, headers = {} } = {}) {
    const options = {
      method,
      headers: { Accept: 'application/json', ...tokenHeaders(), ...headers },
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
    if (data === null || typeof data !== 'object') {
      throw new RequestError('伺服器回應格式不正確，請再試一次。', response.status);
    }
    return data;
  }

  function requireCard(data) {
    if (!data || typeof data !== 'object' || !data.code || typeof data.code.id !== 'string') {
      throw new RequestError('伺服器回應格式不正確，請再試一次。');
    }
    return data.code;
  }

  // -------------------------------------------------------------------------
  // 本期精選兌換碼（角色主視覺 × 目前版本）
  // -------------------------------------------------------------------------

  const FEATURED_ID_PATTERN = /^[a-z0-9-]{1,40}$/;
  const FEATURED_NEW_WINDOW_MS = 7 * 24 * 60 * 60 * 1000;
  const FEATURED_MAX_LATEST = 8;
  const FEATURED_DEFAULT_AGING_HOURS = 24;
  const FEATURED_DEFAULT_STALE_HOURS = 72;
  const FEATURED_REDEEM_PARAM_PATTERN = /^[A-Za-z][A-Za-z0-9_-]{0,31}$/;

  function featuredRedeemInfo(game) {
    const redeem = game && typeof game.redeem === 'object' && game.redeem ? game.redeem : null;
    if (!redeem || typeof redeem.url !== 'string') return null;
    let url;
    try {
      url = new URL(redeem.url);
    } catch {
      return null;
    }
    if (url.protocol !== 'https:') return null;
    const codeParam =
      typeof redeem.code_param === 'string' && FEATURED_REDEEM_PARAM_PATTERN.test(redeem.code_param)
        ? redeem.code_param
        : '';
    const label =
      typeof redeem.label === 'string' && redeem.label.trim()
        ? redeem.label.trim().slice(0, 20)
        : '官網兌換';
    const note =
      typeof redeem.note === 'string' && redeem.note.trim() ? redeem.note.trim().slice(0, 100) : '';
    return { url: url.href, codeParam, label, note };
  }

  function featuredRedeemUrl(info, code) {
    if (!info) return '';
    const url = new URL(info.url);
    if (info.codeParam && code) url.searchParams.set(info.codeParam, code);
    return url.href;
  }

  function featuredRedeemTitle(info, withCode) {
    if (withCode && info.codeParam) return `${info.label}（另開新分頁，自動帶入序號）`;
    return `${info.label}（另開新分頁${info.note ? `；${info.note}` : ''}）`;
  }

  const FEATURED_FRESHNESS_LABELS = {
    fresh: (info) => `資料最新・${formatDataAge(info.ageHours)}前更新`,
    aging: (info) => `${formatDataAge(info.ageHours)}前更新・請留意時效`,
    stale: (info) => `已 ${formatDataAge(info.ageHours)}未更新・可能過期`,
    unknown: () => '無法判斷資料更新時間',
  };

  function formatDataAge(ageHours) {
    if (!Number.isFinite(ageHours)) return '';
    if (ageHours < 1) return '不到 1 小時';
    if (ageHours < 24) return `${Math.floor(ageHours)} 小時`;
    return `${Math.floor(ageHours / 24)} 天`;
  }

  function featuredFreshnessInfo(data) {
    const config =
      data && typeof data.freshness === 'object' && data.freshness ? data.freshness : {};
    const agingRaw = Number(config.aging_hours);
    const agingHours =
      Number.isFinite(agingRaw) && agingRaw > 0 ? agingRaw : FEATURED_DEFAULT_AGING_HOURS;
    const staleRaw = Number(config.stale_hours);
    const staleHours =
      Number.isFinite(staleRaw) && staleRaw >= agingHours
        ? staleRaw
        : Math.max(FEATURED_DEFAULT_STALE_HOURS, agingHours);
    const updatedAt = Date.parse(data && data.updated_at);
    if (!Number.isFinite(updatedAt)) {
      return { status: 'unknown', ageHours: null, agingHours, staleHours };
    }
    const ageHours = Math.max(0, (now() - updatedAt) / 3600000);
    let status = 'fresh';
    if (ageHours >= staleHours) status = 'stale';
    else if (ageHours >= agingHours) status = 'aging';
    return { status, ageHours, agingHours, staleHours };
  }

  function featuredFreshAlertText(info, label) {
    const updated = label ? `（最後更新：${label}）` : '';
    if (info.status === 'stale') {
      return `資料已 ${formatDataAge(info.ageHours)}未更新${updated}，兌換碼可能已過期或失效，請以官方公告為準。`;
    }
    if (info.status === 'aging') {
      return `這份清單整理於 ${formatDataAge(info.ageHours)}前${updated}，部分代碼或期限可能已有變動，兌換前請以官方公告為準。`;
    }
    if (info.status === 'unknown') {
      return '無法判斷這份資料的更新時間，兌換碼可能不是最新，請以官方公告為準。';
    }
    return '';
  }

  function renderFeaturedFreshness(data) {
    const info = featuredFreshnessInfo(data);
    const label = typeof data.updated_label === 'string' ? data.updated_label : '';
    els.featuredFreshness.dataset.status = info.status;
    els.featuredFreshnessText.textContent = FEATURED_FRESHNESS_LABELS[info.status](info);
    els.featuredUpdated.textContent = label ? `最後更新 ${label}` : '最後更新時間未標示';
    const alertText = featuredFreshAlertText(info, label);
    els.featuredFreshAlert.hidden = !alertText;
    els.featuredFreshAlert.dataset.status = info.status;
    els.featuredFreshText.textContent = alertText;
    return info;
  }

  function featuredCodeAddedAt(item) {
    const ts = Date.parse(item && item.added_at);
    return Number.isFinite(ts) ? ts : null;
  }

  function featuredActiveCodes(game) {
    const current = now();
    const codes = Array.isArray(game.codes) ? game.codes : [];
    return codes
      .filter((item) => {
        if (!item || typeof item.code !== 'string' || !item.code.trim()) return false;
        if (item.expires_at) {
          const expiresAt = Date.parse(item.expires_at);
          if (Number.isFinite(expiresAt) && expiresAt <= current) return false;
        }
        return true;
      })
      .sort((a, b) => {
        // 新增日期最新的排最前面；沒有 added_at 的長駐碼排在最後。
        const aTs = featuredCodeAddedAt(a);
        const bTs = featuredCodeAddedAt(b);
        if (aTs === null && bTs === null) return 0;
        if (aTs === null) return 1;
        if (bTs === null) return -1;
        return bTs - aTs;
      });
  }

  function isNewFeaturedCode(item) {
    const ts = featuredCodeAddedAt(item);
    if (ts === null) return false;
    return now() - ts <= FEATURED_NEW_WINDOW_MS;
  }

  function renderFeatured(force = false) {
    const data = state.featuredData;
    if (!data || !Array.isArray(data.games)) {
      els.featured.hidden = true;
      return;
    }

    const entries = [];
    const latest = [];
    for (const game of data.games) {
      if (
        !game ||
        typeof game.name !== 'string' ||
        !FEATURED_ID_PATTERN.test(String(game.id || ''))
      ) {
        continue;
      }
      const activeCodes = featuredActiveCodes(game);
      if (activeCodes.length > 0) {
        const redeem = featuredRedeemInfo(game);
        entries.push({ game, activeCodes, redeem });
        for (const item of activeCodes) {
          if (isNewFeaturedCode(item)) {
            latest.push({ game, item, addedAt: featuredCodeAddedAt(item), redeem });
          }
        }
      }
    }

    if (entries.length === 0) {
      state.featuredKey = '';
      els.featured.hidden = true;
      return;
    }

    const freshnessInfo = featuredFreshnessInfo(data);
    const freshnessText = FEATURED_FRESHNESS_LABELS[freshnessInfo.status](freshnessInfo);
    const freshnessAlert = featuredFreshAlertText(freshnessInfo, data.updated_label || '');
    latest.sort((a, b) => b.addedAt - a.addedAt);
    const latestItems = latest.slice(0, FEATURED_MAX_LATEST);

    // 到期時間一到、資料過期或新碼滿 7 天時，只重畫有變化的精選區，不動看板與焦點。
    const signature = JSON.stringify({
      freshness: [freshnessInfo.status, freshnessText, freshnessAlert, data.updated_label || ''],
      latest: latestItems.map(({ game, item, redeem }) => [
        game.id,
        item.code,
        redeem ? featuredRedeemUrl(redeem, item.code) : '',
      ]),
      entries: entries.map(({ game, activeCodes, redeem }) => [
        game.id,
        game.name,
        game.version,
        game.version_sub || '',
        game.rank,
        redeem ? [redeem.url, redeem.codeParam, redeem.label, redeem.note] : null,
        activeCodes.map((item) => [
          item.code,
          item.expiry_label,
          item.reward,
          item.note,
          isNewFeaturedCode(item),
          redeem && redeem.codeParam ? featuredRedeemUrl(redeem, item.code) : '',
        ]),
      ]),
    });
    if (!force && signature === state.featuredKey) return;
    state.featuredKey = signature;

    renderFeaturedFreshness(data);
    els.featuredDisclaimer.textContent =
      data.disclaimer || '兌換碼整理自官方公告與社群情報，實際可用情形以遊戲內為準。';

    if (latestItems.length > 0) {
      els.featuredLatestList.innerHTML = latestItems
        .map(({ game, item, redeem }) => {
          const redeemUrl = redeem ? featuredRedeemUrl(redeem, item.code) : '';
          return `
            <div class="latest-item">
              <span class="latest-game">${esc(game.name)}</span>
              <code class="latest-code">${esc(item.code)}</code>
              <button class="latest-copy" type="button" data-featured-copy data-code="${esc(
                item.code
              )}" aria-label="複製 ${esc(game.name)} 兌換碼 ${esc(item.code)}">
                <svg aria-hidden="true"><use href="#i-copy"></use></svg><span>複製</span>
              </button>
              ${
                redeemUrl
                  ? `<a class="latest-redeem" href="${esc(redeemUrl)}" target="_blank" rel="noopener noreferrer" aria-label="前往 ${esc(
                      game.name
                    )} ${esc(redeem.label)} ${esc(item.code)}（另開新分頁）" title="${esc(
                      featuredRedeemTitle(redeem, true)
                    )}"><svg aria-hidden="true"><use href="#i-external"></use></svg></a>`
                  : ''
              }
            </div>`;
        })
        .join('');
      els.featuredLatest.hidden = false;
    } else {
      els.featuredLatestList.innerHTML = '';
      els.featuredLatest.hidden = true;
    }

    els.featuredGrid.innerHTML = entries
      .map(({ game, activeCodes, redeem }, index) => {
        const wide = entries.length % 2 === 1 && index === entries.length - 1;
        const version = game.version ? esc(game.version) : '—';
        const cardRedeemUrl = redeem ? featuredRedeemUrl(redeem, '') : '';
        const codeRows = activeCodes
          .map((item) => {
            const isNew = isNewFeaturedCode(item);
            const note = item.note
              ? `<span class="sep">·</span><span class="note">${esc(item.note)}</span>`
              : '';
            const codeRedeemUrl =
              redeem && redeem.codeParam ? featuredRedeemUrl(redeem, item.code) : '';
            return `
              <div class="featured-code" role="listitem">
                <div class="featured-code-info">
                  <div class="featured-code-head">
                    <code class="featured-code-value">${esc(item.code)}</code>
                    ${isNew ? '<span class="featured-new">最新</span>' : ''}
                  </div>
                  <span class="featured-code-reward">${esc(item.reward || '獎勵依遊戲內公告')}</span>
                  <span class="featured-code-expiry">
                    <svg aria-hidden="true"><use href="#i-clock"></use></svg>${esc(
                      item.expiry_label || '期限依官方公告'
                    )}${note}
                  </span>
                </div>
                <div class="featured-code-actions">
                  ${
                    codeRedeemUrl
                      ? `<a class="featured-redeem" href="${esc(codeRedeemUrl)}" target="_blank" rel="noopener noreferrer" aria-label="前往 ${esc(
                          game.name
                        )} ${esc(redeem.label)}並帶入序號 ${esc(item.code)}（另開新分頁）" title="官網兌換・自動帶入序號（另開新分頁）"><svg aria-hidden="true"><use href="#i-external"></use></svg><span>${esc(
                          redeem.label
                        )}</span></a>`
                      : ''
                  }
                  <button class="featured-copy" type="button" data-featured-copy data-code="${esc(
                    item.code
                  )}" aria-label="複製 ${esc(game.name)} 兌換碼 ${esc(item.code)}">
                    <svg aria-hidden="true"><use href="#i-copy"></use></svg><span>複製</span>
                  </button>
                </div>
              </div>`;
          })
          .join('');

        const creditBits = [game.art_credit, game.source_label ? `資料：${game.source_label}` : '']
          .filter(Boolean)
          .map(esc)
          .join('・');

        const cardRedeemLink = redeem
          ? `<a class="featured-redeem-link" href="${esc(cardRedeemUrl)}" target="_blank" rel="noopener noreferrer" title="${esc(
              featuredRedeemTitle(redeem, false)
            )}"><svg aria-hidden="true"><use href="#i-external"></use></svg><span>${esc(
              redeem.label
            )}</span><span class="sr-only">（另開新分頁）</span></a>`
          : '';

        const redeemNote =
          redeem && redeem.note
            ? `<p class="featured-redeem-note"><svg aria-hidden="true"><use href="#i-info"></use></svg><span>${esc(
                redeem.note
              )}</span></p>`
            : '';

        return `
          <article class="featured-card${wide ? ' is-wide' : ''}" data-featured-id="${esc(game.id)}">
            <div class="featured-art art-${esc(game.id)}" role="img" aria-label="${esc(game.name)} 角色主視覺"></div>
            <div class="featured-top">
              <span class="featured-rank">
                <svg aria-hidden="true"><use href="#i-flame"></use></svg>巴哈熱門 <b>#${esc(game.rank ?? '—')}</b>
              </span>
              <span class="featured-version"><span>目前版本</span><strong>${version}</strong></span>
            </div>
            <div class="featured-content">
              <div class="featured-title-row">
                <div>
                  <h3>${esc(game.name)}</h3>
                  <p class="featured-sub">${esc(game.version_sub || `目前版本 ${game.version || ''}`)}</p>
                </div>
                <div class="featured-title-actions">
                  ${cardRedeemLink}
                  <button class="featured-board-link" type="button" data-featured-game="${esc(
                    game.name
                  )}" aria-label="查看 ${esc(game.name)} 的玩家分享序號">
                    <span>看玩家分享</span><svg aria-hidden="true"><use href="#i-arrow-down"></use></svg>
                  </button>
                </div>
              </div>
              <div class="featured-codes" role="list" aria-label="${esc(game.name)} 目前可用兌換碼">${codeRows}</div>
              ${redeemNote}
              <p class="featured-credit">${creditBits}</p>
            </div>
          </article>`;
      })
      .join('');

    els.featured.hidden = false;
  }

  async function loadFeatured() {
    try {
      let data;
      try {
        data = await api('/api/featured');
      } catch (apiError) {
        // 伺服器 API 暫時不可用時，退回靜態檔；新鮮度由瀏覽器以伺服器同步時鐘判斷。
        const response = await fetch('/data/featured-games.json', { cache: 'no-cache' });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        data = await response.json();
      }
      if (!data || !Array.isArray(data.games)) throw new Error('資料格式不正確');
      syncClock(data.server_now);

      const byGame = new Map();
      for (const game of data.games) {
        if (
          game &&
          typeof game.name === 'string' &&
          FEATURED_ID_PATTERN.test(String(game.id || '')) &&
          Number.isFinite(Number(game.rank))
        ) {
          byGame.set(game.name, game);
        }
      }

      state.featuredData = data;
      state.featuredByGame = byGame;
      renderFeatured(true);

      // 看板若已先畫好，補上角色主視覺、目前版本與巴哈排名標籤。
      if (state.loaded) {
        state.lastRenderedKey = null;
        renderAll();
      }
    } catch (error) {
      console.warn('精選兌換碼資料載入失敗，已隱藏精選區塊。', error);
      state.featuredData = null;
      state.featuredByGame = new Map();
      els.featured.hidden = true;
    }
  }

  async function handleFeaturedCopy(button) {
    const code = button.dataset.code || '';
    if (!code) return;
    const copied = await copyText(code);
    if (!copied) {
      showToast('瀏覽器不允許自動複製，請選取兌換碼後手動複製。', 'error');
      return;
    }
    showToast(`已複製 ${code}，快到遊戲裡兌換吧！`, 'success');
    if (!button.isConnected) return;

    const original = button.innerHTML;
    button.classList.add('is-copied');
    button.innerHTML = `<svg aria-hidden="true"><use href="#i-check"></use></svg><span>已複製</span>`;
    window.clearTimeout(button._copyTimer);
    button._copyTimer = window.setTimeout(() => {
      if (button.isConnected) {
        button.classList.remove('is-copied');
        button.innerHTML = original;
      }
    }, 1800);
  }

  function showFeaturedGameOnBoard(gameName) {
    state.filter = 'all';
    state.game = gameName;
    state.category = 'all';
    state.query = '';
    els.searchInput.value = '';
    els.searchClear.hidden = true;
    syncUrl();
    renderAll();

    const board = $('#codes');
    if (board) {
      const reduceMotion =
        window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      board.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth', block: 'start' });
    }
  }

  // -------------------------------------------------------------------------
  // 檢視資料：篩選、分組、排序
  // -------------------------------------------------------------------------

  function matchesQuery(card, needle) {
    if (!needle) return true;
    if (card.game.toLocaleLowerCase().includes(needle)) return true;
    if (typeof card.note === 'string' && card.note.toLocaleLowerCase().includes(needle)) return true;
    if (typeof card.source === 'string' && card.source.toLocaleLowerCase().includes(needle)) return true;
    if (card.category && card.category !== 'standard') {
      const meta = CATEGORY_META[card.category];
      if (meta && meta.label.toLocaleLowerCase().includes(needle)) return true;
    }
    return false;
  }

  function buildView() {
    const needle = state.query.trim().toLocaleLowerCase();
    const inCategory = (card) => state.category === 'all' || card.category === state.category;
    const inGame = (card) => state.game === 'all' || card.game === state.game;

    // 狀態分頁的數字：套用「目前遊戲 + 序號類型 + 搜尋」，不套用狀態。
    const tabBase = state.codes.filter(
      (card) => inGame(card) && inCategory(card) && matchesQuery(card, needle)
    );
    const tabCounts = { all: tabBase.length, available: 0, claimed: 0, used: 0 };
    for (const card of tabBase) tabCounts[card.status] += 1;

    const visible = tabBase.filter((card) => state.filter === 'all' || card.status === state.filter);

    // 遊戲專區的數字：套用「目前狀態 + 序號類型 + 搜尋」，不套用遊戲。
    const gameBase = state.codes.filter(
      (card) =>
        (state.filter === 'all' || card.status === state.filter) &&
        inCategory(card) &&
        matchesQuery(card, needle)
    );
    const gameCounts = new Map();
    for (const card of gameBase) {
      gameCounts.set(card.game, (gameCounts.get(card.game) || 0) + 1);
    }
    const games = new Set(gameBase.map((card) => card.game));
    if (state.game !== 'all') games.add(state.game);

    // 序號類型的數字：套用「目前狀態 + 遊戲 + 搜尋」，不套用類型。
    const categoryBase = state.codes.filter(
      (card) =>
        (state.filter === 'all' || card.status === state.filter) &&
        inGame(card) &&
        matchesQuery(card, needle)
    );
    const categoryCounts = new Map();
    for (const card of categoryBase) {
      const category = normalizeCategory(card.category);
      categoryCounts.set(category, (categoryCounts.get(category) || 0) + 1);
    }
    const categories = new Set(categoryBase.map((card) => normalizeCategory(card.category)));
    if (state.category !== 'all') categories.add(state.category);

    return {
      needle,
      tabBase,
      tabCounts,
      visible,
      gameCounts,
      gameBaseCount: gameBase.length,
      games: Array.from(games),
      categoryCounts,
      categoryBaseCount: categoryBase.length,
      categories: Array.from(categories),
    };
  }

  function sortVisible(list) {
    return list.slice().sort((a, b) => {
      if (state.filter === 'all') {
        const rankDiff = (STATUS_RANK[a.status] ?? 9) - (STATUS_RANK[b.status] ?? 9);
        if (rankDiff !== 0) return rankDiff;
      }
      if (a.status === 'claimed' && b.status === 'claimed') {
        // 自己領取的排在最前面，領取後才不會被別人的保留區塊擠到下面。
        const mineDiff = Number(b.claimed_by_me === true) - Number(a.claimed_by_me === true);
        if (mineDiff !== 0) return mineDiff;
        return (a.claim_expires_at || 0) - (b.claim_expires_at || 0);
      }
      if (a.status === 'used' && b.status === 'used') {
        return (b.used_at || 0) - (a.used_at || 0) || b.created_at - a.created_at;
      }
      return b.created_at - a.created_at || b.id.localeCompare(a.id);
    });
  }

  function groupByGame(visible) {
    const map = new Map();
    for (const card of visible) {
      if (!map.has(card.game)) map.set(card.game, []);
      map.get(card.game).push(card);
    }

    const groups = [];
    for (const [game, cards] of map) {
      const counts = { available: 0, claimed: 0, used: 0 };
      let latest = 0;
      for (const card of cards) {
        counts[card.status] += 1;
        const activity = card.status === 'used' ? card.used_at || card.created_at : card.created_at;
        if (activity > latest) latest = activity;
      }
      groups.push({
        game,
        cards: sortVisible(cards),
        counts,
        activeCount: counts.available + counts.claimed,
        latest,
      });
    }

    groups.sort(
      (a, b) =>
        b.activeCount - a.activeCount ||
        b.latest - a.latest ||
        a.game.localeCompare(b.game, 'zh-Hant')
    );
    return groups;
  }

  // -------------------------------------------------------------------------
  // 渲染
  // -------------------------------------------------------------------------

  function makeRenderKey() {
    return JSON.stringify({
      filter: state.filter,
      game: state.game,
      category: state.category,
      query: state.query,
      loaded: state.loaded,
      loadError: state.loadError,
      busy: Array.from(state.busyIds).sort(),
      codes: state.codes.map((card) => [
        card.id,
        card.status,
        card.kind,
        card.category,
        card.source,
        card.game,
        card.note,
        card.code,
        card.created_at,
        card.used_at,
        card.claim_expires_at,
        card.claimed_by_me,
        card.owned_by_me,
      ]),
    });
  }

  function renderStats() {
    let available = 0;
    let claimed = 0;
    let used = 0;
    for (const card of state.codes) {
      if (card.status === 'available') available += 1;
      else if (card.status === 'claimed') claimed += 1;
      else if (card.status === 'used') used += 1;
    }
    els.statAvailable.textContent = String(available);
    els.statClaimed.textContent = String(claimed);
    els.statUsed.textContent = String(used);
  }

  function renderFilterTabs(view) {
    for (const tab of $$('.filter-tab')) {
      const filter = tab.dataset.filter;
      tab.setAttribute('aria-pressed', String(filter === state.filter));
      const countEl = $('.tab-count', tab);
      if (countEl) countEl.textContent = String(view.tabCounts[filter] ?? 0);
    }
  }

  function renderGameBar(view) {
    const shouldShow = state.loaded && (view.games.length > 0 || state.game !== 'all');
    els.gameBar.hidden = !shouldShow;
    if (!shouldShow) {
      els.gameChips.innerHTML = '';
      return;
    }

    const sortedGames = view.games.slice().sort((a, b) => {
      const countDiff = (view.gameCounts.get(b) || 0) - (view.gameCounts.get(a) || 0);
      if (countDiff !== 0) return countDiff;
      if (a === state.game) return -1;
      if (b === state.game) return 1;
      return a.localeCompare(b, 'zh-Hant');
    });

    const chips = [
      {
        game: 'all',
        label: '全部遊戲',
        count: view.gameBaseCount,
        dotClass: 'tone-all',
      },
      ...sortedGames.map((game) => ({
        game,
        label: game,
        count: view.gameCounts.get(game) || 0,
        dotClass: `tone-${toneFor(game)}`,
      })),
    ];

    els.gameChips.innerHTML = chips
      .map(
        (chip) => `
        <button class="game-chip" type="button" data-game-chip="${esc(chip.game)}" aria-pressed="${
          chip.game === state.game
        }" title="${esc(chip.label)}">
          <i class="game-dot ${chip.dotClass}" aria-hidden="true"></i>
          <span class="game-chip-name">${esc(chip.label)}</span>
          <span class="chip-count">${chip.count}</span>
        </button>`
      )
      .join('');
  }

  function renderCategoryBar(view) {
    const hasTypedCode = state.codes.some((card) => normalizeCategory(card.category) !== 'standard');
    const shouldShow = state.loaded && (hasTypedCode || state.category !== 'all');
    els.typeBar.hidden = !shouldShow;
    if (!shouldShow) {
      els.typeChips.innerHTML = '';
      return;
    }

    const categories = CATEGORY_ORDER.filter(
      (category) => view.categoryCounts.has(category) || category === state.category
    );
    const chips = [
      { category: 'all', label: '全部類型', count: view.categoryBaseCount, icon: '' },
      ...categories.map((category) => ({
        category,
        label: CATEGORY_META[category].chipLabel,
        count: view.categoryCounts.get(category) || 0,
        icon: CATEGORY_META[category].icon,
      })),
    ];

    els.typeChips.innerHTML = chips
      .map(
        (chip) => `
        <button class="game-chip type-chip" type="button" data-type-chip="${chip.category}" aria-pressed="${
          chip.category === state.category
        }" title="${esc(chip.label)}">
          ${chip.icon ? `<svg aria-hidden="true"><use href="#${chip.icon}"></use></svg>` : ''}
          <span class="game-chip-name">${esc(chip.label)}</span>
          <span class="chip-count">${chip.count}</span>
        </button>`
      )
      .join('');
  }

  function summaryFor(view) {
    if (!state.loaded) return state.loadError ? '無法載入序號' : '正在載入序號…';
    if (state.codes.length === 0) return '看板目前沒有序號';
    if (view.visible.length === 0) return '找不到符合條件的序號';
    const where = state.game === 'all' ? '全部遊戲' : state.game;
    const typeText = state.category === 'all' ? '' : ` · ${CATEGORY_META[state.category].label}`;
    const statusText = { all: '共', available: '可用', claimed: '使用中', used: '已使用' }[
      state.filter
    ];
    return `${where}${typeText} · ${statusText} ${view.visible.length} 組序號`;
  }

  function emptyArtHtml(iconId, isError = false) {
    return `
      <div class="empty-art${isError ? ' is-error' : ''}" aria-hidden="true">
        <span class="empty-art-back"></span>
        <span class="empty-art-front"><svg><use href="#${iconId}"></use></svg></span>
      </div>`;
  }

  function errorStateHtml(message) {
    return `
      <div class="empty-state">
        ${emptyArtHtml('i-alert', true)}
        <h3>看板暫時連不上</h3>
        <p>${esc(message)}</p>
        <div class="empty-actions">
          <button class="btn btn-dark" type="button" data-action="retry">
            <svg aria-hidden="true"><use href="#i-refresh"></use></svg><span>重新連線</span>
          </button>
        </div>
      </div>`;
  }

  function emptyStateHtml(view) {
    if (state.codes.length === 0) {
      return `
        <div class="empty-state">
          ${emptyArtHtml('i-ticket')}
          <h3>看板還空空的，等你貼第一組</h3>
          <p>手邊有沒用到的序號嗎？貼上來、選好遊戲，讓它找到下一個需要的人。</p>
          <div class="empty-actions">
            <button class="btn btn-coral" type="button" data-open-post>
              <svg aria-hidden="true"><use href="#i-plus"></use></svg><span>分享第一組序號</span>
            </button>
          </div>
        </div>`;
    }

    const filters = [];
    if (state.query) filters.push(`搜尋「${esc(state.query)}」`);
    if (state.game !== 'all') filters.push(`遊戲「${esc(state.game)}」`);
    if (state.category !== 'all') filters.push(`類型「${CATEGORY_META[state.category].label}」`);
    if (state.filter !== 'all') filters.push(`狀態「${STATUS_LABELS[state.filter]}」`);
    const filterText = filters.join('、');

    return `
      <div class="empty-state">
        ${emptyArtHtml('i-search')}
        <h3>這個條件下沒有序號</h3>
        <p>目前${filterText}沒有符合的結果。換個條件，或清除篩選看看全部序號。</p>
        <div class="empty-actions">
          <button class="btn btn-dark" type="button" data-action="clear-filters">
            <svg aria-hidden="true"><use href="#i-refresh"></use></svg><span>清除篩選</span>
          </button>
          <button class="btn btn-outline" type="button" data-open-post>
            <svg aria-hidden="true"><use href="#i-plus"></use></svg><span>分享新序號</span>
          </button>
        </div>
      </div>`;
  }

  function renderPanel(card, mine, countdownText) {
    if (card.status === 'used') {
      return `
        <div class="used-panel">
          <svg aria-hidden="true"><use href="#i-check-circle"></use></svg>
          <span>已使用，序號已移除</span>
        </div>`;
    }

    if (card.kind === 'multi') {
      return `
        <div class="code-panel">
          <div class="code-panel-head">
            <span class="kind-tag"><svg aria-hidden="true"><use href="#i-infinity"></use></svg>多人可用序號</span>
            <span class="code-hint">大家都能兌換</span>
          </div>
          <code class="code-value is-visible">${esc(card.code || '')}</code>
        </div>`;
    }

    if (card.status === 'claimed' && mine) {
      return `
        <div class="code-panel">
          <div class="code-panel-head">
            <span class="kind-tag"><svg aria-hidden="true"><use href="#i-bolt"></use></svg>一次性序號</span>
            <span class="code-hint">
              <svg aria-hidden="true"><use href="#i-clock"></use></svg>為你保留
              <span class="countdown" data-countdown="${card.claim_expires_at}">${countdownText}</span>
            </span>
          </div>
          <code class="code-value is-visible">${esc(card.code || '')}</code>
        </div>`;
    }

    if (card.status === 'claimed') {
      return `
        <div class="code-panel">
          <div class="code-panel-head">
            <span class="kind-tag"><svg aria-hidden="true"><use href="#i-bolt"></use></svg>一次性序號</span>
            <span class="code-hint">
              <svg aria-hidden="true"><use href="#i-clock"></use></svg>有人兌換中
              <span class="countdown" data-countdown="${card.claim_expires_at}">${countdownText}</span>
            </span>
          </div>
          <code class="code-value is-masked" aria-label="序號已隱藏，有人正在兌換">${EMPTY_TOKENS}</code>
        </div>`;
    }

    return `
      <div class="code-panel">
        <div class="code-panel-head">
          <span class="kind-tag"><svg aria-hidden="true"><use href="#i-bolt"></use></svg>一次性序號</span>
          <span class="code-hint"><svg aria-hidden="true"><use href="#i-lock"></use></svg>領取後顯示</span>
        </div>
        <code class="code-value is-masked" aria-label="序號已隱藏，領取後顯示">${EMPTY_TOKENS}</code>
      </div>`;
  }

  function renderCard(card) {
    const current = now();
    const tone = toneFor(card.game);
    const busy = state.busyIds.has(card.id);
    const busyAttr = busy ? ' disabled aria-busy="true"' : '';
    const mine = card.claimed_by_me === true;
    const category = normalizeCategory(card.category);
    const categoryMeta = CATEGORY_META[category];
    const typePill =
      category !== 'standard'
        ? `<span class="type-pill is-${category}"><svg aria-hidden="true"><use href="#${categoryMeta.icon}"></use></svg>${esc(categoryMeta.label)}</span>`
        : '';
    const sourceHtml =
      category !== 'standard' && card.source
        ? `<p class="card-source is-${category}"><svg aria-hidden="true"><use href="#${categoryMeta.icon}"></use></svg><span>${esc(card.source)}</span></p>`
        : '';

    let pill;
    if (card.status === 'available' && card.kind === 'multi') {
      pill = `<span class="status-pill is-multi"><svg aria-hidden="true"><use href="#i-infinity"></use></svg>多人可用</span>`;
    } else if (card.status === 'available') {
      pill = `<span class="status-pill is-available"><i class="pill-dot" aria-hidden="true"></i>可用</span>`;
    } else if (card.status === 'claimed') {
      pill = `<span class="status-pill is-claimed"><i class="pill-dot" aria-hidden="true"></i>使用中</span>`;
    } else {
      pill = `<span class="status-pill is-used"><svg aria-hidden="true"><use href="#i-check"></use></svg>已使用</span>`;
    }

    const countdownText =
      card.claim_expires_at !== null && card.claim_expires_at !== undefined
        ? formatCountdown(card.claim_expires_at, current)
        : '00:00';

    const note = card.note
      ? `<p class="card-note"><svg aria-hidden="true"><use href="#i-note"></use></svg><span>${esc(
          card.note
        )}</span></p>`
      : '';

    let metaHtml;
    if (card.status === 'used') {
      const usedAt = card.used_at || card.created_at;
      metaHtml = `<span data-reltime="${usedAt}" data-reltime-verb="使用">${esc(
        timePhrase(usedAt, current, '使用')
      )}</span>`;
    } else {
      metaHtml = `<span data-reltime="${card.created_at}" data-reltime-verb="分享">${esc(
        timePhrase(card.created_at, current, '分享')
      )}</span>`;
    }

    if (card.owned_by_me) {
      metaHtml += `<button class="btn-quiet btn-quiet-danger btn-meta-delete" type="button" data-action="delete"${busyAttr} aria-label="刪除這則分享"><svg aria-hidden="true"><use href="#i-trash"></use></svg><span>刪除</span></button>`;
    }

    let actionsHtml = '';
    let asideHtml = '';

    if (card.status === 'available' && card.kind === 'single') {
      actionsHtml = `
        <div class="card-actions">
          <button class="btn btn-sm btn-coral" type="button" data-action="claim"${busyAttr}>
            <svg aria-hidden="true"><use href="#i-bolt"></use></svg><span>${busy ? '領取中…' : '領取序號'}</span>
          </button>
          <button class="btn-quiet" type="button" data-action="use-direct"${busyAttr}>
            <svg aria-hidden="true"><use href="#i-check"></use></svg><span>回報已使用</span>
          </button>
        </div>`;
    } else if (card.status === 'available' && card.kind === 'multi') {
      actionsHtml = `
        <div class="card-actions">
          <button class="btn btn-sm btn-dark" type="button" data-action="copy">
            <svg aria-hidden="true"><use href="#i-copy"></use></svg><span>複製序號</span>
          </button>
        </div>`;
    } else if (card.status === 'claimed' && mine) {
      actionsHtml = `
        <div class="card-actions">
          <button class="btn btn-sm btn-dark" type="button" data-action="copy">
            <svg aria-hidden="true"><use href="#i-copy"></use></svg><span>複製序號</span>
          </button>
          <button class="btn btn-sm btn-teal" type="button" data-action="use-mine"${busyAttr}>
            <svg aria-hidden="true"><use href="#i-check"></use></svg><span>${busy ? '處理中…' : '我已經用掉了'}</span>
          </button>
          <button class="btn-quiet" type="button" data-action="release"${busyAttr}>
            <svg aria-hidden="true"><use href="#i-undo"></use></svg><span>放回序號</span>
          </button>
        </div>`;
    } else if (card.status === 'claimed') {
      asideHtml = `<span class="card-aside">保留到期會自動釋出</span>`;
    }

    return `
      <article class="code-card" data-id="${card.id}" data-status="${card.status}" data-kind="${
        card.kind
      }" data-category="${category}" data-mine="${mine ? 'true' : 'false'}">
        <div class="card-top">
          <div class="card-badges">
            <span class="game-badge tone-${tone}" title="${esc(card.game)}">
              <svg aria-hidden="true"><use href="#i-gamepad"></use></svg><span>${esc(card.game)}</span>
            </span>
            ${typePill}
          </div>
          ${pill}
        </div>
        ${sourceHtml}
        ${renderPanel(card, mine, countdownText)}
        ${note}
        <div class="card-footer">
          <div class="card-meta">${metaHtml}</div>
          ${actionsHtml}
          ${asideHtml}
        </div>
      </article>`;
  }

  function summarizeGroup(game, cards) {
    const counts = { available: 0, claimed: 0, used: 0 };
    for (const card of cards) counts[card.status] += 1;
    return { game, cards, counts };
  }

  function renderGroupHead(group, titleId) {
    const meta = state.featuredByGame.get(group.game);
    const tone = toneFor(group.game);
    const statBits = [];
    if (group.counts.available > 0) {
      statBits.push(`<span class="group-stat is-available"><i aria-hidden="true"></i>可用 ${group.counts.available}</span>`);
    }
    if (group.counts.claimed > 0) {
      statBits.push(`<span class="group-stat is-claimed"><i aria-hidden="true"></i>使用中 ${group.counts.claimed}</span>`);
    }
    if (group.counts.used > 0) {
      statBits.push(`<span class="group-stat is-used"><i aria-hidden="true"></i>已使用 ${group.counts.used}</span>`);
    }

    const artHtml = meta
      ? `<div class="game-group-art art-${esc(meta.id)}" aria-hidden="true"></div>`
      : '';
    const metaBits = meta
      ? `<span class="group-version"><span>目前版本</span> ${esc(meta.version || '—')}</span><span class="group-rank">巴哈 #${esc(meta.rank)}</span>`
      : '';

    return `
      <div class="game-group-head${meta ? ' has-art' : ''}">
        ${artHtml}
        <div class="game-group-title">
          <span class="group-dot tone-${tone}" aria-hidden="true"></span>
          <h3 id="${titleId}">${esc(group.game)}</h3>
          ${metaBits}
          <span class="group-count">${group.cards.length} 組序號</span>
        </div>
        <div class="game-group-stats">${statBits.join('')}</div>
      </div>`;
  }

  function renderGameGroup(group, index) {
    return `
      <section class="game-group" aria-labelledby="game-group-title-${index}">
        ${renderGroupHead(group, `game-group-title-${index}`)}
        <div class="code-grid">${group.cards.map(renderCard).join('')}</div>
      </section>`;
  }

  function renderBoard(view) {
    // 重新渲染時，盡量把焦點留在原本操作的按鈕上（鍵盤與讀屏友善）。
    const active = document.activeElement;
    let focusInfo = null;
    if (active && active !== document.body && els.boardContent.contains(active) && active.dataset.action) {
      const activeCard = active.closest('.code-card');
      if (activeCard) focusInfo = { id: activeCard.dataset.id, action: active.dataset.action };
    }

    if (!state.loaded) {
      els.boardContent.innerHTML = state.loadError ? errorStateHtml(state.loadError) : SKELETON_HTML;
      return;
    }

    if (view.visible.length === 0) {
      els.boardContent.innerHTML = emptyStateHtml(view);
      return;
    }

    if (state.game === 'all') {
      const groups = groupByGame(view.visible);
      els.boardContent.innerHTML = `<div class="game-groups">${groups
        .map((group, index) => renderGameGroup(group, index))
        .join('')}</div>`;
    } else {
      const sorted = sortVisible(view.visible);
      const focusGroup = summarizeGroup(state.game, sorted);
      els.boardContent.innerHTML = `
        <section class="game-group is-focus" aria-labelledby="game-focus-title">
          ${renderGroupHead(focusGroup, 'game-focus-title')}
          <div class="code-grid">${sorted.map(renderCard).join('')}</div>
        </section>`;
    }

    if (state.freshId) {
      const freshCard = els.boardContent.querySelector(`.code-card[data-id="${state.freshId}"]`);
      if (freshCard) freshCard.classList.add('is-fresh');
    }

    if (focusInfo) {
      const selector = `.code-card[data-id="${focusInfo.id}"] [data-action="${focusInfo.action}"]`;
      const target = els.boardContent.querySelector(selector);
      if (target && !target.disabled) target.focus({ preventScroll: true });
    }
  }

  function renderAll(force = false) {
    const view = buildView();
    state.view = view;
    const key = makeRenderKey();
    if (!force && key === state.lastRenderedKey) return;
    state.lastRenderedKey = key;

    renderStats();
    renderFilterTabs(view);
    renderGameBar(view);
    renderCategoryBar(view);
    renderBoard(view);
    els.resultSummary.textContent = summaryFor(view);
  }

  // -------------------------------------------------------------------------
  // 載入與輪詢
  // -------------------------------------------------------------------------

  function showConnectionBanner(message) {
    els.connectionText.textContent = message;
    const retryButton = $('[data-action="retry"]', els.connectionBanner);
    if (retryButton) {
      retryButton.disabled = false;
      const label = $('span', retryButton);
      if (label) label.textContent = '立即重試';
    }
    els.connectionBanner.hidden = false;
  }

  function pruneStores() {
    const byId = new Map(state.codes.map((card) => [card.id, card]));
    let claimsChanged = false;
    for (const id of Object.keys(claims)) {
      const card = byId.get(id);
      const stillMine = card && card.status === 'claimed' && card.claimed_by_me === true;
      if (!stillMine) {
        delete claims[id];
        claimsChanged = true;
      }
    }
    let ownersChanged = false;
    for (const id of Object.keys(owners)) {
      if (!byId.has(id)) {
        delete owners[id];
        ownersChanged = true;
      }
    }
    if (claimsChanged) writeStore(CLAIM_KEY, claims);
    if (ownersChanged) writeStore(OWNER_KEY, owners);
  }

  async function loadCodes({ silent = false } = {}) {
    const seq = ++state.loadSeq;
    try {
      const data = await api('/api/codes');
      if (seq !== state.loadSeq) return;
      if (!Array.isArray(data.codes)) {
        throw new RequestError('伺服器回應格式不正確，請再試一次。');
      }
      // 只有在第一次載入或從錯誤狀態恢復時才強制重畫；
      // 平常輪詢若資料沒變，renderAll 會跳過，避免每 10 秒把選取文字、focus 與按鈕狀態洗掉。
      const wasUnloadedOrError = !state.loaded || Boolean(state.loadError);
      syncClock(data.server_now);
      if (state.featuredData) renderFeatured();
      state.codes = data.codes;
      state.loaded = true;
      state.loadError = '';
      pruneStores();
      els.connectionBanner.hidden = true;
      if (wasUnloadedOrError) state.lastRenderedKey = null;
      renderAll();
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
      showConnectionBanner(
        state.loaded
          ? `${message}（目前顯示的資料可能不是最新，會自動重試）`
          : message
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
    await loadCodes({ silent: false });
    if (button && button.isConnected) {
      button.disabled = false;
      if (label) label.textContent = button.closest('.connection-banner') ? '立即重試' : '重新連線';
    }
  }

  // -------------------------------------------------------------------------
  // Toast 與確認視窗
  // -------------------------------------------------------------------------

  function showToast(message, tone = 'info') {
    // 一次只留一則，新訊息直接取代舊訊息，避免連續操作時堆疊遮住卡片按鈕。
    els.toastStack.replaceChildren();
    const toast = document.createElement('div');
    toast.className = `toast is-${tone}`;
    toast.setAttribute('role', tone === 'error' ? 'alert' : 'status');
    toast.innerHTML = `<svg aria-hidden="true"><use href="#${
      TOAST_ICONS[tone] || TOAST_ICONS.info
    }"></use></svg><span></span>`;
    $('span', toast).textContent = message;
    els.toastStack.appendChild(toast);
    window.requestAnimationFrame(() => toast.classList.add('is-visible'));
    window.setTimeout(
      () => {
        toast.classList.remove('is-visible');
        window.setTimeout(() => toast.remove(), 280);
      },
      tone === 'error' ? 4300 : 3300
    );
  }

  function syncModalLock() {
    document.documentElement.classList.toggle('modal-open', Boolean(document.querySelector('dialog[open]')));
  }

  function confirmAction({
    title,
    message,
    confirmLabel = '確認',
    cancelLabel = '取消',
    tone = 'neutral',
    icon,
  }) {
    return new Promise((resolve) => {
      if (confirmResolver) {
        const previous = confirmResolver;
        confirmResolver = null;
        previous(false);
        if (els.confirmDialog.open) els.confirmDialog.close();
      }

      const toneConfig = CONFIRM_TONES[tone] || CONFIRM_TONES.neutral;
      els.confirmIcon.className = `confirm-icon ${toneConfig.iconClass}`;
      els.confirmIcon.innerHTML = `<svg aria-hidden="true"><use href="#${
        icon || toneConfig.icon
      }"></use></svg>`;
      els.confirmTitle.textContent = title;
      els.confirmMessage.textContent = message;
      els.confirmOk.textContent = confirmLabel;
      els.confirmOk.className = `btn ${toneConfig.buttonClass}`;
      els.confirmOk.disabled = false;
      els.confirmCancel.textContent = cancelLabel;
      els.confirmCancel.disabled = false;

      confirmResolver = resolve;
      els.confirmDialog.showModal();
      document.documentElement.classList.add('modal-open');
      // 預設把焦點放在「取消」，避免誤按 Enter 造成不可復原的操作。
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

  // -------------------------------------------------------------------------
  // 卡片操作
  // -------------------------------------------------------------------------

  function setBusy(id, busy) {
    if (busy) state.busyIds.add(id);
    else state.busyIds.delete(id);
    renderAll();
  }

  function revealCard(cardId, block = 'nearest') {
    const el = els.boardContent.querySelector(`.code-card[data-id="${cardId}"]`);
    if (!el) return null;
    const reduceMotion =
      window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    el.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth', block });
    return el;
  }

  function applyCard(card) {
    const index = state.codes.findIndex((item) => item.id === card.id);
    if (index >= 0) state.codes[index] = card;
    else state.codes.unshift(card);

    if (card.kind === 'single' && !(card.status === 'claimed' && card.claimed_by_me === true)) {
      if (claims[card.id]) {
        delete claims[card.id];
        writeStore(CLAIM_KEY, claims);
      }
    }

    renderAll();

    if (state.freshId === card.id) {
      const cardEl = revealCard(card.id, 'nearest');
      if (cardEl) cardEl.classList.add('is-fresh');
    }
  }

  async function handleClaim(card) {
    if (state.busyIds.has(card.id)) return;
    setBusy(card.id, true);
    try {
      const data = await api(`/api/codes/${card.id}/claim`, { method: 'POST', body: {} });
      const updated = requireCard(data);
      if (typeof data.claim_token !== 'string' || !data.claim_token) {
        throw new RequestError('伺服器回應格式不正確，請再試一次。');
      }
      syncClock(data.server_now);
      claims[card.id] = data.claim_token;
      writeStore(CLAIM_KEY, claims);
      state.busyIds.delete(card.id);
      applyCard(updated);
      showToast('已為你保留 10 分鐘，兌換後記得回報！', 'success');

      // 領取後卡片狀態會從「可用」變成「使用中」，用平滑捲動把剛揭曉的序號帶回視野，
      // 再把焦點移到「複製序號」，方便鍵盤使用者直接操作。
      revealCard(card.id, 'nearest');
      const copyButton = els.boardContent.querySelector(
        `.code-card[data-id="${card.id}"] [data-action="copy"]`
      );
      if (copyButton) copyButton.focus({ preventScroll: true });
      loadCodes({ silent: true });
    } catch (error) {
      state.busyIds.delete(card.id);
      renderAll();
      showToast(
        error instanceof RequestError ? error.message : '領取失敗，請再試一次。',
        'error'
      );
      loadCodes({ silent: true });
    }
  }

  async function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      try {
        await navigator.clipboard.writeText(text);
        return true;
      } catch {
        /* 繼續嘗試舊版後備方案 */
      }
    }
    const helper = $('#clipboardHelper');
    const previouslyFocused = document.activeElement;
    helper.textContent = text;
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
    helper.textContent = '';
    if (previouslyFocused && typeof previouslyFocused.focus === 'function') {
      try {
        previouslyFocused.focus({ preventScroll: true });
      } catch {
        /* ignore */
      }
    }
    return copied;
  }

  function selectCodeText(cardId) {
    const codeEl = els.boardContent.querySelector(
      `.code-card[data-id="${cardId}"] .code-value.is-visible`
    );
    if (!codeEl) return;
    try {
      const range = document.createRange();
      range.selectNodeContents(codeEl);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
    } catch {
      /* ignore */
    }
  }

  async function handleCopy(card, button) {
    if (!card.code) {
      showToast('序號目前沒有顯示，正在重新整理。', 'error');
      loadCodes({ silent: true });
      return;
    }
    const copied = await copyText(card.code);
    if (copied) {
      showToast('序號已複製，快去兌換吧！', 'success');
      if (button && button.isConnected) {
        const original = button.innerHTML;
        button.classList.add('is-copied');
        button.innerHTML = `<svg aria-hidden="true"><use href="#i-check"></use></svg><span>已複製</span>`;
        window.clearTimeout(button._copyTimer);
        button._copyTimer = window.setTimeout(() => {
          if (button.isConnected) {
            button.classList.remove('is-copied');
            button.innerHTML = original;
          }
        }, 1800);
      }
    } else {
      selectCodeText(card.id);
      showToast('瀏覽器不允許自動複製，已幫你選取序號，請手動複製。', 'error');
    }
  }

  async function handleUse(card, mine) {
    if (state.busyIds.has(card.id)) return;
    const confirmed = await confirmAction({
      tone: 'success',
      icon: 'i-check-circle',
      title: mine ? '已經兌換成功了嗎？' : '回報這組序號已被使用？',
      message: mine
        ? '標記後，這組序號會立刻下架，其他人不會再花時間輸入。此動作無法復原。'
        : '只有在序號已經被兌換，或你確定它已失效時才標記。標記後序號會永久移除，無法復原。',
      confirmLabel: mine ? '我已經用掉了' : '標記為已使用',
      cancelLabel: '先不要',
    });
    if (!confirmed || state.busyIds.has(card.id)) return;

    setBusy(card.id, true);
    try {
      const data = await api(`/api/codes/${card.id}/use`, {
        method: 'POST',
        body: { claim_token: claims[card.id] || '' },
      });
      const updated = requireCard(data);
      syncClock(data.server_now);
      if (claims[card.id]) {
        delete claims[card.id];
        writeStore(CLAIM_KEY, claims);
      }
      state.busyIds.delete(card.id);
      applyCard(updated);
      showToast('已標記為使用，序號已下架。謝謝你讓下一個人少走冤枉路！', 'success');
      loadCodes({ silent: true });
    } catch (error) {
      state.busyIds.delete(card.id);
      renderAll();
      showToast(
        error instanceof RequestError ? error.message : '標記失敗，請再試一次。',
        'error'
      );
      loadCodes({ silent: true });
    }
  }

  async function handleRelease(card) {
    if (state.busyIds.has(card.id)) return;
    const claimToken = claims[card.id];
    if (!claimToken) {
      showToast('找不到領取憑證，這組序號可能已經自動釋出。', 'info');
      loadCodes({ silent: true });
      return;
    }

    const confirmed = await confirmAction({
      tone: 'warn',
      icon: 'i-undo',
      title: '要把序號放回看板嗎？',
      message: '如果還沒兌換，放回後其他人就能立刻領取，你目前的 10 分鐘保留會取消。',
      confirmLabel: '放回序號',
      cancelLabel: '繼續保留',
    });
    if (!confirmed || state.busyIds.has(card.id)) return;

    setBusy(card.id, true);
    try {
      const data = await api(`/api/codes/${card.id}/release`, {
        method: 'POST',
        body: { claim_token: claimToken },
      });
      const updated = requireCard(data);
      syncClock(data.server_now);
      if (claims[card.id]) {
        delete claims[card.id];
        writeStore(CLAIM_KEY, claims);
      }
      state.busyIds.delete(card.id);
      applyCard(updated);
      revealCard(card.id, 'nearest');
      showToast('已放回看板，謝謝你沒有霸佔序號。', 'success');
      loadCodes({ silent: true });
    } catch (error) {
      state.busyIds.delete(card.id);
      renderAll();
      showToast(
        error instanceof RequestError ? error.message : '放回失敗，請再試一次。',
        'error'
      );
      loadCodes({ silent: true });
    }
  }

  async function handleDelete(card) {
    if (state.busyIds.has(card.id)) return;
    const ownerToken = owners[card.id];
    if (!ownerToken) {
      showToast('找不到分享者憑證，無法刪除這則分享。', 'error');
      return;
    }

    const confirmed = await confirmAction({
      tone: 'danger',
      icon: 'i-trash',
      title: '要刪除這則分享嗎？',
      message:
        card.status === 'used'
          ? '刪除後，這則已使用的紀錄會從看板消失，無法復原。'
          : card.status === 'claimed'
            ? '有人正在兌換這組序號。刪除後，對方會無法完成兌換，也無法復原。'
            : '刪除後，序號會立刻從看板移除，其他人就領取不到了，無法復原。',
      confirmLabel: '刪除分享',
      cancelLabel: '保留',
    });
    if (!confirmed || state.busyIds.has(card.id)) return;

    setBusy(card.id, true);
    try {
      await api(`/api/codes/${card.id}`, {
        method: 'DELETE',
        headers: { 'X-Owner-Token': ownerToken },
      });
      state.busyIds.delete(card.id);
      state.codes = state.codes.filter((item) => item.id !== card.id);
      delete owners[card.id];
      delete claims[card.id];
      writeStore(OWNER_KEY, owners);
      writeStore(CLAIM_KEY, claims);
      renderAll();
      showToast('已刪除這則分享。', 'success');
      loadCodes({ silent: true });
    } catch (error) {
      state.busyIds.delete(card.id);
      renderAll();
      showToast(
        error instanceof RequestError ? error.message : '刪除失敗，請再試一次。',
        'error'
      );
      loadCodes({ silent: true });
    }
  }

  function fireAction(promise) {
    if (promise && typeof promise.catch === 'function') {
      promise.catch((error) => {
        console.error(error);
        showToast('操作失敗，請再試一次。', 'error');
      });
    }
  }

  // -------------------------------------------------------------------------
  // 張貼表單
  // -------------------------------------------------------------------------

  function initPresetTones() {
    for (const chip of $$('.preset-chip', els.gamePresets)) {
      const dot = $('.preset-dot', chip);
      if (dot) dot.classList.add(`tone-${toneFor(chip.dataset.gamePreset)}`);
    }
  }

  function syncPresetChips() {
    const value = els.gameInput.value.trim();
    for (const chip of $$('.preset-chip', els.gamePresets)) {
      const selected = chip.dataset.gamePreset === value;
      chip.setAttribute('aria-pressed', String(selected));
    }
  }

  function updateNoteCount() {
    els.noteCount.textContent = String(els.noteInput.value.length);
  }

  function selectedCategory() {
    const input = els.postForm.querySelector('input[name="category"]:checked');
    return normalizeCategory(input ? input.value : 'standard');
  }

  function updateSourceCount() {
    els.sourceCount.textContent = String(els.sourceInput.value.length);
  }

  function updateCategoryUI() {
    const category = selectedCategory();
    const meta = CATEGORY_META[category];
    const typed = category !== 'standard';
    els.sourceField.hidden = !typed;
    els.sourceInput.disabled = !typed;
    if (typed) {
      els.sourceLabelText.textContent = meta.sourceLabel;
      els.sourceInput.placeholder = meta.placeholder;
      els.sourceHint.textContent = meta.hint;
    } else {
      // 切回一般序號時清掉來源，避免把不相關的品牌文字送出或留在畫面上。
      els.sourceInput.value = '';
      clearFieldInvalid(els.sourceInput);
    }
    updateSourceCount();
  }

  function clearPostError() {
    els.postError.hidden = true;
    els.postError.textContent = '';
  }

  function clearFieldInvalid(field) {
    if (field) field.removeAttribute('aria-invalid');
  }

  function dismissPostError() {
    if (!els.postError.hidden) clearPostError();
  }

  function showPostError(message, field = null) {
    els.postError.textContent = message;
    els.postError.hidden = false;
    if (field) {
      field.setAttribute('aria-invalid', 'true');
      field.focus({ preventScroll: false });
    }
    // 手機版是底部彈出視窗，確保錯誤訊息一定在可視範圍內。
    if (typeof els.postError.scrollIntoView === 'function') {
      els.postError.scrollIntoView({ block: 'nearest' });
    }
  }

  function setPosting(posting) {
    state.posting = posting;
    els.postSubmit.disabled = posting;
    els.postSubmit.classList.toggle('is-loading', posting);
    const label = $('.btn-label', els.postSubmit);
    if (label) label.textContent = posting ? '張貼中…' : '張貼序號';
    for (const closer of $$('[data-close-post]', els.postDialog)) closer.disabled = posting;
  }

  function openPostDialog(trigger = null) {
    if (els.postDialog.open) return;
    const active = document.activeElement;
    postReturnFocus =
      trigger instanceof HTMLElement
        ? trigger
        : active instanceof HTMLElement && active !== document.body
          ? active
          : null;
    clearPostError();
    syncPresetChips();
    updateNoteCount();
    updateCategoryUI();
    els.postDialog.showModal();
    document.documentElement.classList.add('modal-open');
    window.requestAnimationFrame(() => {
      const target = els.gameInput.value.trim() ? els.codeInput : els.gameInput;
      target.focus({ preventScroll: true });
    });
  }

  function closePostDialog() {
    if (state.posting) return;
    if (els.postDialog.open) els.postDialog.close();
  }

  function restorePostFocus() {
    const target =
      postReturnFocus && postReturnFocus !== document.body && document.contains(postReturnFocus)
        ? postReturnFocus
        : $('.btn-header');
    postReturnFocus = null;
    if (target) target.focus({ preventScroll: true });
  }

  async function handlePostSubmit(event) {
    event.preventDefault();
    if (state.posting) return;

    clearPostError();
    clearFieldInvalid(els.gameInput);
    clearFieldInvalid(els.codeInput);
    clearFieldInvalid(els.noteInput);
    clearFieldInvalid(els.sourceInput);

    const game = els.gameInput.value.trim();
    const code = els.codeInput.value.trim();
    const kindInput = els.postForm.querySelector('input[name="kind"]:checked');
    const kind = kindInput ? kindInput.value : 'single';
    const category = selectedCategory();
    const source = category === 'standard' ? '' : els.sourceInput.value.trim();
    const note = els.noteInput.value.trim();

    if (!game) {
      showPostError('請填寫遊戲名稱，或點選上方快速按鈕。', els.gameInput);
      return;
    }
    if (game.length > 40) {
      showPostError('遊戲名稱最多 40 個字。', els.gameInput);
      return;
    }
    if (!code) {
      showPostError('請貼上要分享的序號。', els.codeInput);
      return;
    }
    if (source.length > 40) {
      showPostError('來源／合作品牌最多 40 個字。', els.sourceInput);
      return;
    }
    if (note.length > 200) {
      showPostError('備註最多 200 個字。', els.noteInput);
      return;
    }

    setPosting(true);
    try {
      const data = await api('/api/codes', {
        method: 'POST',
        body: { game, code, kind, category, source, note },
      });
      const created = requireCard(data);
      if (typeof data.owner_token !== 'string' || !data.owner_token) {
        throw new RequestError('伺服器回應格式不正確，請再試一次。');
      }
      syncClock(data.server_now);
      owners[created.id] = data.owner_token;
      writeStore(OWNER_KEY, owners);

      // 重設表單與篩選，確保剛貼上的序號一定看得到。
      els.postForm.reset();
      els.gameInput.value = '';
      updateNoteCount();
      syncPresetChips();
      updateCategoryUI();
      clearFieldInvalid(els.gameInput);
      clearFieldInvalid(els.codeInput);
      clearFieldInvalid(els.noteInput);
      clearFieldInvalid(els.sourceInput);
      clearPostError();

      state.filter = 'all';
      state.game = 'all';
      state.category = 'all';
      state.query = '';
      els.searchInput.value = '';
      els.searchClear.hidden = true;
      syncUrl();

      setPosting(false);
      els.postDialog.close();
      syncModalLock();

      state.freshId = created.id;
      applyCard(created);
      showToast('已分享！序號已加入看板。', 'success');
      window.clearTimeout(freshTimer);
      freshTimer = window.setTimeout(() => {
        if (state.freshId === created.id) state.freshId = null;
        const el = els.boardContent.querySelector(`.code-card[data-id="${created.id}"]`);
        if (el) el.classList.remove('is-fresh');
      }, FRESH_MS);

      loadCodes({ silent: true });
    } catch (error) {
      setPosting(false);
      showPostError(
        error instanceof RequestError ? error.message : '張貼失敗，請稍後再試。'
      );
    }
  }

  // -------------------------------------------------------------------------
  // 時鐘：倒數與相對時間
  // -------------------------------------------------------------------------

  function tick() {
    const current = now();

    for (const el of $$('[data-countdown]')) {
      const expiresAt = Number(el.dataset.countdown);
      if (!Number.isFinite(expiresAt)) continue;
      const text = formatCountdown(expiresAt, current);
      if (el.textContent !== text) el.textContent = text;
      if (expiresAt <= current && Date.now() - lastExpiryKick > 2500) {
        lastExpiryKick = Date.now();
        loadCodes({ silent: true });
      }
    }

    for (const el of $$('[data-reltime]')) {
      const timestamp = Number(el.dataset.reltime);
      if (!Number.isFinite(timestamp)) continue;
      const text = timePhrase(timestamp, current, el.dataset.reltimeVerb || '');
      if (el.textContent !== text) el.textContent = text;
    }
  }

  function resetFilters() {
    state.filter = 'all';
    state.game = 'all';
    state.category = 'all';
    state.query = '';
    els.searchInput.value = '';
    els.searchClear.hidden = true;
    syncUrl();
    renderAll();
  }

  // -------------------------------------------------------------------------
  // 事件綁定
  // -------------------------------------------------------------------------

  function bindEvents() {
    // 全站：開啟張貼視窗、跳到可用序號、關閉張貼視窗
    document.addEventListener('click', (event) => {
      const opener = event.target.closest('[data-open-post]');
      if (opener) {
        event.preventDefault();
        openPostDialog(opener);
        return;
      }

      const jump = event.target.closest('[data-jump-available]');
      if (jump) {
        state.filter = 'available';
        state.game = 'all';
        state.category = 'all';
        state.query = '';
        els.searchInput.value = '';
        els.searchClear.hidden = true;
        syncUrl();
        renderAll();
        return;
      }

      const closer = event.target.closest('[data-close-post]');
      if (closer) {
        event.preventDefault();
        closePostDialog();
      }
    });

    // 狀態分頁
    for (const tab of $$('.filter-tab')) {
      tab.addEventListener('click', () => {
        const next = tab.dataset.filter;
        if (!STATUS_VALUES.includes(next) || next === state.filter) return;
        state.filter = next;
        syncUrl();
        renderAll();
      });
    }

    // 遊戲專區
    els.gameChips.addEventListener('click', (event) => {
      const chip = event.target.closest('[data-game-chip]');
      if (!chip) return;
      const next = chip.dataset.gameChip;
      if (next === state.game) return;
      state.game = next;
      syncUrl();
      renderAll();
    });

    // 序號類型（一般／飲料合作／通路合作／實體活動）
    els.typeChips.addEventListener('click', (event) => {
      const chip = event.target.closest('[data-type-chip]');
      if (!chip) return;
      const next = chip.dataset.typeChip;
      if (!CATEGORY_VALUES.includes(next) || next === state.category) return;
      state.category = next;
      syncUrl();
      renderAll();
    });

    // 搜尋
    els.searchInput.addEventListener('input', () => {
      els.searchClear.hidden = els.searchInput.value.length === 0;
      state.query = els.searchInput.value.trim().slice(0, 60);
      syncUrl();
      renderAll();
    });

    els.searchClear.addEventListener('click', () => {
      els.searchInput.value = '';
      els.searchClear.hidden = true;
      state.query = '';
      syncUrl();
      renderAll();
      els.searchInput.focus({ preventScroll: true });
    });

    // 最新兌換碼（本週新增列與遊戲卡片）：複製、或跳到該遊戲的玩家分享
    els.featured.addEventListener('click', (event) => {
      const copyButton = event.target.closest('[data-featured-copy]');
      if (copyButton) {
        fireAction(handleFeaturedCopy(copyButton));
        return;
      }
      const boardButton = event.target.closest('[data-featured-game]');
      if (boardButton) showFeaturedGameOnBoard(boardButton.dataset.featuredGame);
    });

    // 看板卡片動作（事件委派）
    els.boardContent.addEventListener('click', (event) => {
      const button = event.target.closest('[data-action]');
      if (!button || !els.boardContent.contains(button)) return;
      const action = button.dataset.action;

      if (action === 'retry') {
        fireAction(handleRetry(button));
        return;
      }
      if (action === 'clear-filters') {
        resetFilters();
        return;
      }

      const cardEl = button.closest('.code-card');
      const card = cardEl
        ? state.codes.find((item) => item.id === cardEl.dataset.id)
        : null;
      if (!card) {
        showToast('這則序號已經不存在，正在重新整理。', 'info');
        loadCodes({ silent: true });
        return;
      }

      if (action === 'claim') fireAction(handleClaim(card));
      else if (action === 'copy') fireAction(handleCopy(card, button));
      else if (action === 'use-mine') fireAction(handleUse(card, true));
      else if (action === 'use-direct') fireAction(handleUse(card, false));
      else if (action === 'release') fireAction(handleRelease(card));
      else if (action === 'delete') fireAction(handleDelete(card));
    });

    // 連線警報的立即重試
    els.connectionBanner.addEventListener('click', (event) => {
      const button = event.target.closest('[data-action="retry"]');
      if (button) fireAction(handleRetry(button));
    });

    // 張貼視窗
    els.postForm.addEventListener('submit', (event) => {
      fireAction(handlePostSubmit(event));
    });

    els.postDialog.addEventListener('click', (event) => {
      if (event.target === els.postDialog) closePostDialog();
    });
    els.postDialog.addEventListener('cancel', (event) => {
      if (state.posting) event.preventDefault();
    });
    els.postDialog.addEventListener('close', () => {
      syncModalLock();
      restorePostFocus();
    });

    initPresetTones();

    els.gamePresets.addEventListener('click', (event) => {
      const chip = event.target.closest('[data-game-preset]');
      if (!chip) return;
      els.gameInput.value = chip.dataset.gamePreset;
      clearFieldInvalid(els.gameInput);
      dismissPostError();
      syncPresetChips();
      els.codeInput.focus({ preventScroll: true });
    });

    els.gameInput.addEventListener('input', () => {
      clearFieldInvalid(els.gameInput);
      dismissPostError();
      syncPresetChips();
    });
    els.codeInput.addEventListener('input', () => {
      clearFieldInvalid(els.codeInput);
      dismissPostError();
    });
    els.noteInput.addEventListener('input', () => {
      clearFieldInvalid(els.noteInput);
      dismissPostError();
      updateNoteCount();
    });
    for (const radio of $$('input[name="kind"]', els.postForm)) {
      radio.addEventListener('change', dismissPostError);
    }
    for (const radio of $$('input[name="category"]', els.postForm)) {
      radio.addEventListener('change', () => {
        dismissPostError();
        updateCategoryUI();
      });
    }
    els.sourceInput.addEventListener('input', () => {
      clearFieldInvalid(els.sourceInput);
      dismissPostError();
      updateSourceCount();
    });

    // 確認視窗
    els.confirmOk.addEventListener('click', () => settleConfirm(true));
    els.confirmCancel.addEventListener('click', () => settleConfirm(false));
    els.confirmDialog.addEventListener('cancel', (event) => {
      event.preventDefault();
      settleConfirm(false);
    });
    els.confirmDialog.addEventListener('click', (event) => {
      if (event.target === els.confirmDialog) settleConfirm(false);
    });

    // 分頁重新可見、網路恢復時立刻更新
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible') loadCodes({ silent: true });
    });
    window.addEventListener('online', () => loadCodes({ silent: true }));

    // 同一個瀏覽器開了多個分頁時，同步領取／分享者憑證。
    window.addEventListener('storage', (event) => {
      if (event.key === null || event.key === CLAIM_KEY || event.key === OWNER_KEY) {
        claims = readStore(CLAIM_KEY);
        owners = readStore(OWNER_KEY);
        loadCodes({ silent: true });
      }
    });
  }

  // -------------------------------------------------------------------------
  // 啟動
  // -------------------------------------------------------------------------

  function init() {
    els.searchInput.value = state.query;
    els.searchClear.hidden = state.query.length === 0;
    updateNoteCount();
    updateCategoryUI();
    bindEvents();
    window.setInterval(tick, 1000);
    window.setInterval(() => {
      if (document.visibilityState === 'visible') loadCodes({ silent: true });
    }, REFRESH_MS);
    // 每分鐘檢查一次精選兌換碼是否到期；沒有變化時 renderFeatured 不會重畫。
    window.setInterval(() => {
      if (state.featuredData) renderFeatured();
    }, 60 * 1000);
    loadCodes({ silent: false });
    loadFeatured();
  }

  init();
})();
