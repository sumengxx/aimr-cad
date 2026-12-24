const test = require('node:test');
const assert = require('node:assert/strict');
const ai = require('../web/workbench/ai-settings.js');

test('parseFallbackModels deduplicates, strips primary model, and caps at 4', () => {
  assert.deepEqual(
    ai.parseFallbackModels('qwen3.8-27b，intern-s2, kimi-k3.1-pro, qwen3.8-27b; Sage-S2.1-Flash, A, B', 'kimi-k3.1-pro'),
    ['qwen3.8-27b', 'intern-s2', 'Sage-S2.1-Flash', 'A'],
  );
  const payload = ai.buildSavePayload('custom', 'gpt-4o', ' https://relay.example.com/v1 ', 'o4-mini, gpt-4o');
  assert.deepEqual(payload, {
    provider: 'custom',
    model: 'gpt-4o',
    base_url: 'https://relay.example.com/v1',
    fallback_models: ['o4-mini'],
  });
});

test('describeProviderCapabilities reports direct/vision/zero-key metadata accurately', () => {
  const ollama = ai.DEFAULT_PROVIDERS.find((p) => p.id === 'ollama');
  const ollamaDesc = ai.describeProviderCapabilities(ollama, 'qwen2.5vl:7b');
  assert.ok(ollamaDesc.includes('免 API Key'));
  assert.ok(ollamaDesc.includes('支持自定义 Base URL'));
  assert.ok(ollamaDesc.includes('支持视觉读图'));

  const deepseek = ai.DEFAULT_PROVIDERS.find((p) => p.id === 'deepseek');
  const dsDesc = ai.describeProviderCapabilities(deepseek, 'deepseek-chat');
  assert.ok(dsDesc.includes('纯文本建模'));
  assert.ok(dsDesc.includes('免代理直连'));
});

test('mountWorkbenchAI loads provider catalog, toggles custom base_url, and emits fallback headers', async () => {
  const elements = {};
  function makeEl(id, extra = {}) {
    const listeners = {};
    const el = {
      id,
      value: '',
      hidden: false,
      disabled: false,
      placeholder: '',
      textContent: '',
      innerHTML: '',
      dataset: {},
      children: [],
      addEventListener(ev, fn) { (listeners[ev] ||= []).push(fn); },
      dispatch(ev) { for (const fn of (listeners[ev] || [])) fn({ preventDefault() {} }); },
      replaceChildren() { this.children = []; },
      appendChild(c) { this.children.push(c); },
      focus() {},
      ...extra,
    };
    elements[id] = el;
    return el;
  }
  ['workbenchAIForm', 'partProvider', 'partBaseUrlRow', 'partBaseUrl', 'partModel',
   'modelPresets', 'modelCapabilityHint', 'partFallbacks', 'partKey',
   'saveWorkbenchAI', 'testWorkbenchAI', 'workbenchAIStatus'].forEach((id) => makeEl(id));

  const doc = {
    getElementById: (id) => elements[id] || null,
    createElement: () => makeEl('btn_' + Math.random()),
    querySelectorAll: () => [],
  };

  const calls = [];
  const fetchFn = async (url, init = {}) => {
    calls.push([url, init]);
    if (url === '/api/workbench/ai-providers') {
      return { ok: true, json: async () => ({ providers: ai.DEFAULT_PROVIDERS }) };
    }
    if (url === '/api/workbench/ai-settings' && (!init.method || init.method === 'GET')) {
      return {
        ok: true,
        json: async () => ({
          provider: 'discovery',
          model: 'kimi-k3.1-pro',
          base_url: '',
          fallback_models: ['qwen3.8-27b', 'intern-s2'],
          has_key: true,
        }),
      };
    }
    if (url === '/api/workbench/ai-settings' && init.method === 'PUT') {
      const b = JSON.parse(init.body);
      return { ok: true, json: async () => ({ ...b, has_key: Boolean(b.provider) }) };
    }
    return { ok: true, json: async () => ({ ok: true }) };
  };

  const ctrl = ai.mountWorkbenchAI(doc, fetchFn, {});
  const payload = {};
  const hdrs = await ctrl.headers(payload);
  assert.equal(payload.provider, 'discovery');
  assert.equal(payload.model, 'kimi-k3.1-pro');
  assert.deepEqual(payload.fallback_models, ['qwen3.8-27b', 'intern-s2']);
  assert.deepEqual(hdrs, { 'X-AIMR-AI-Settings': '1' });
  assert.equal(elements.partBaseUrlRow.hidden, true);

  // Switch to Ollama -> shows base URL row & requires no API key!
  elements.partProvider.value = 'ollama';
  elements.partProvider.dispatch('change');
  assert.equal(elements.partBaseUrlRow.hidden, false);
  elements.partModel.value = 'qwen2.5vl:7b';
  elements.partBaseUrl.value = 'http://127.0.0.1:11434/v1';
  const olPayload = {};
  const olHdrs = await ctrl.headers(olPayload);
  assert.equal(olPayload.provider, 'ollama');
  assert.equal(olPayload.base_url, 'http://127.0.0.1:11434/v1');
  assert.deepEqual(olHdrs, { Authorization: 'Bearer ollama' });
});
