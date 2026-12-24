(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.workbenchThemeSwitcher = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  const THEMES = Object.freeze({
    anime_sky: '晴空绘境 · 二次元插画风',
    classic: '经典工业蓝图',
  });
  const DEFAULT_THEME = 'anime_sky';
  const STORAGE_KEY = 'aimr_theme';

  function normalizeTheme(theme) {
    return typeof theme === 'string' && Object.prototype.hasOwnProperty.call(THEMES, theme) ? theme : DEFAULT_THEME;
  }

  function applyTheme(theme, deps = {}) {
    const doc = deps.document || (typeof document !== 'undefined' ? document : null);
    const active = normalizeTheme(theme);
    const dataset = doc?.documentElement?.dataset;
    if (dataset) dataset.theme = active;
    try {
      const storage = deps.storage ?? doc?.defaultView?.localStorage;
      storage?.setItem(STORAGE_KEY, active);
    } catch {
      // Theme switching still works when storage is blocked.
    }
    const ThemeEvent = doc?.defaultView?.CustomEvent;
    if (ThemeEvent) doc.dispatchEvent(new ThemeEvent('aimr:themechange', { bubbles: true, detail: { theme: active } }));
    return active;
  }

  function mountThemeSwitcher(deps = {}) {
    const doc = deps.document || (typeof document !== 'undefined' ? document : null);
    const button = doc?.getElementById('themeToggleBtn');
    if (!button) return null;
    let initial = doc.documentElement.dataset.theme;
    try {
      const storage = deps.storage ?? doc.defaultView?.localStorage;
      initial = storage?.getItem(STORAGE_KEY) ?? initial;
    } catch {
      // Keep the theme set before the first paint.
    }

    function syncButton(theme) {
      const anime = theme === 'anime_sky';
      button.textContent = anime ? '🎨 晴空绘境' : '📐 经典蓝图';
      button.setAttribute('aria-label', `当前主题：${THEMES[theme]}，切换到${THEMES[anime ? 'classic' : 'anime_sky']}`);
    }

    const options = { ...deps, document: doc };
    doc.addEventListener('aimr:themechange', (event) => syncButton(event.detail.theme));
    button.addEventListener('click', () => {
      applyTheme(doc.documentElement.dataset.theme === 'anime_sky' ? 'classic' : 'anime_sky', options);
    });
    applyTheme(initial, options);
    return button;
  }

  return { THEMES, DEFAULT_THEME, normalizeTheme, applyTheme, mountThemeSwitcher };
});
