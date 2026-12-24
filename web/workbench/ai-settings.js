/* R7 Multi-Model & Multi-Provider AI Settings Drawer (UMD-compatible for browser & Node tests) */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.workbenchAIHelper = api;
  }
  if (typeof document !== 'undefined' && document.getElementById('workbenchAIForm')) {
    api.mountWorkbenchAI(document, typeof fetch === 'function' ? fetch.bind(globalThis) : null, root);
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  const DEFAULT_PROVIDERS = [
    {
      id: 'discovery',
      label: 'Discovery 中转站（多模态主力）',
      default_endpoint: 'https://discovery-api.intern-ai.org.cn/v1/chat/completions',
      requires_api_key: true,
      allows_custom_base_url: false,
      direct_no_proxy: true,
      notes: '国内直连免代理，自动关闭冗余思考链以提速省额',
      presets: [
        { id: 'kimi-k3.1-pro', label: 'kimi-k3.1-pro（推荐·高精度看图）', vision: true },
        { id: 'qwen3.8-27b', label: 'qwen3.8-27b（极速多模态）', vision: true },
        { id: 'intern-s2', label: 'intern-s2（通用多模态）', vision: true },
        { id: 'deepseek-v4.1-flash-1017', label: 'deepseek-v4.1-flash-1017', vision: true },
        { id: 'Sage-S2.1-Flash', label: 'Sage-S2.1-Flash', vision: true },
        { id: 'Sage-A1.5', label: 'Sage-A1.5', vision: true },
        { id: 'Agents-A1', label: 'Agents-A1', vision: true },
      ],
    },
    {
      id: 'deepseek',
      label: 'DeepSeek 官方',
      default_endpoint: 'https://api.deepseek.com/chat/completions',
      requires_api_key: true,
      allows_custom_base_url: false,
      direct_no_proxy: true,
      notes: '国内直连免代理，文字建模强；官方接口不含视觉读图',
      presets: [
        { id: 'deepseek-chat', label: 'deepseek-chat（文字主力）', vision: false },
        { id: 'deepseek-reasoner', label: 'deepseek-reasoner（深度推理）', vision: false },
      ],
    },
    {
      id: 'qwen',
      label: '通义千问（阿里云百炼）',
      default_endpoint: 'https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions',
      requires_api_key: true,
      allows_custom_base_url: false,
      direct_no_proxy: true,
      notes: '国内直连免代理，支持 Qwen-VL 视觉与 Qwen3 系列',
      presets: [
        { id: 'qwen-vl-max', label: 'qwen-vl-max（视觉主力）', vision: true },
        { id: 'qwen2.5-vl-72b-instruct', label: 'qwen2.5-vl-72b-instruct', vision: true },
        { id: 'qwen-plus', label: 'qwen-plus（文字）', vision: false },
      ],
    },
    {
      id: 'moonshot',
      label: '月之暗面 Kimi 官方',
      default_endpoint: 'https://api.moonshot.cn/v1/chat/completions',
      requires_api_key: true,
      allows_custom_base_url: false,
      direct_no_proxy: true,
      notes: '国内直连免代理，支持 Kimi 视觉与长上下文模型',
      presets: [
        { id: 'moonshot-v1-8k-vision-preview', label: 'moonshot-v1-8k-vision-preview', vision: true },
        { id: 'kimi-k2-0711-preview', label: 'kimi-k2-0711-preview', vision: false },
      ],
    },
    {
      id: 'zhipu',
      label: '智谱清言 GLM（BigModel）',
      default_endpoint: 'https://open.bigmodel.cn/api/paas/v4/chat/completions',
      requires_api_key: true,
      allows_custom_base_url: false,
      direct_no_proxy: true,
      notes: '国内直连免代理，支持 GLM-4.5V 视觉读图',
      presets: [
        { id: 'glm-4.5v', label: 'glm-4.5v（视觉主力）', vision: true },
        { id: 'glm-4-plus', label: 'glm-4-plus（文字）', vision: false },
      ],
    },
    {
      id: 'siliconflow',
      label: '硅基流动 SiliconFlow',
      default_endpoint: 'https://api.siliconflow.cn/v1/chat/completions',
      requires_api_key: true,
      allows_custom_base_url: false,
      direct_no_proxy: true,
      notes: '国内直连聚合开源模型',
      presets: [
        { id: 'Qwen/Qwen2.5-VL-72B-Instruct', label: 'Qwen2.5-VL-72B-Instruct', vision: true },
        { id: 'deepseek-ai/DeepSeek-V3', label: 'DeepSeek-V3', vision: false },
      ],
    },
    {
      id: 'openai',
      label: 'OpenAI 官方',
      default_endpoint: 'https://api.openai.com/v1/chat/completions',
      requires_api_key: true,
      allows_custom_base_url: false,
      direct_no_proxy: false,
      notes: '自动适配 o1/o3/o4-mini/gpt-5 无 temperature 与 max_completion_tokens 方言',
      presets: [
        { id: 'gpt-4o', label: 'gpt-4o', vision: true },
        { id: 'gpt-4.1', label: 'gpt-4.1', vision: true },
        { id: 'o4-mini', label: 'o4-mini', vision: true },
      ],
    },
    {
      id: 'gemini',
      label: 'Google Gemini（OpenAI 兼容接口）',
      default_endpoint: 'https://generativelanguage.googleapis.com/v1beta/openai/chat/completions',
      requires_api_key: true,
      allows_custom_base_url: false,
      direct_no_proxy: false,
      notes: '原生多模态工程图理解强',
      presets: [
        { id: 'gemini-2.5-pro', label: 'gemini-2.5-pro', vision: true },
        { id: 'gemini-2.5-flash', label: 'gemini-2.5-flash', vision: true },
      ],
    },
    {
      id: 'openrouter',
      label: 'OpenRouter 聚合网关',
      default_endpoint: 'https://openrouter.ai/api/v1/chat/completions',
      requires_api_key: true,
      allows_custom_base_url: false,
      direct_no_proxy: false,
      notes: '单 Key 接入 Gemini / Claude / GPT / Qwen',
      presets: [
        { id: 'google/gemini-2.5-pro', label: 'google/gemini-2.5-pro', vision: true },
        { id: 'anthropic/claude-sonnet-4', label: 'anthropic/claude-sonnet-4', vision: true },
        { id: 'openai/gpt-4o', label: 'openai/gpt-4o', vision: true },
      ],
    },
    {
      id: 'ollama',
      label: '本地 Ollama（免 Key 离线模型）',
      default_endpoint: 'http://127.0.0.1:11434/v1/chat/completions',
      requires_api_key: false,
      allows_custom_base_url: true,
      direct_no_proxy: true,
      notes: '仅限本机回环地址，无需 API Key，零数据外发',
      presets: [
        { id: 'qwen2.5vl:7b', label: 'qwen2.5vl:7b（本地视觉）', vision: true },
        { id: 'qwen2.5-coder:14b', label: 'qwen2.5-coder:14b（本地代码）', vision: false },
      ],
    },
    {
      id: 'lmstudio',
      label: '本地 LM Studio（免 Key 离线模型）',
      default_endpoint: 'http://127.0.0.1:1234/v1/chat/completions',
      requires_api_key: false,
      allows_custom_base_url: true,
      direct_no_proxy: true,
      notes: '仅限本机回环地址（默认 1234 端口），无需 API Key，支持本地 GGUF/MLX 模型',
      presets: [
        { id: 'qwen2.5-vl-7b-instruct', label: 'qwen2.5-vl-7b-instruct（本地视觉）', vision: true },
        { id: 'qwen2.5-coder-14b-instruct', label: 'qwen2.5-coder-14b-instruct（本地代码）', vision: false },
      ],
    },
    {
      id: 'custom',
      label: '自定义 OpenAI 兼容中转站',
      default_endpoint: '',
      requires_api_key: true,
      allows_custom_base_url: true,
      direct_no_proxy: false,
      notes: '填写任意兼容 /v1/chat/completions 的 HTTPS 地址（或本机回环 HTTP）',
      presets: [],
    },
  ];

  function parseFallbackModels(raw, primaryModel) {
    const prim = String(primaryModel || '').trim();
    const parts = Array.isArray(raw)
      ? raw.map((x) => String(x || '').trim())
      : String(raw || '').split(/[,，;；\r\n]+/).map((x) => x.trim());
    const out = [];
    for (const item of parts) {
      if (!item || item === prim || out.includes(item)) continue;
      out.push(item);
      if (out.length >= 4) break;
    }
    return out;
  }

  function buildSavePayload(providerId, modelName, baseUrl, fallbackRaw) {
    const provider = String(providerId || '').trim();
    const model = String(modelName || '').trim();
    const cleanUrl = String(baseUrl || '').trim();
    const fallback_models = parseFallbackModels(fallbackRaw, model);
    return {
      provider,
      model,
      base_url: cleanUrl,
      fallback_models,
    };
  }

  function describeProviderCapabilities(spec, modelName) {
    if (!spec) return '';
    const bits = [];
    if (spec.direct_no_proxy) bits.push('国内/本机免代理直连');
    if (spec.requires_api_key === false) bits.push('免 API Key');
    if (spec.allows_custom_base_url) bits.push('支持自定义 Base URL');
    const modLow = String(modelName || '').trim().toLowerCase();
    const preset = (spec.presets || []).find((p) => String(p.id).toLowerCase() === modLow);
    if (preset) {
      bits.push(preset.vision ? '支持视觉读图' : '纯文本建模');
    }
    if (spec.notes) bits.push(spec.notes);
    return bits.join(' · ');
  }

  function mountWorkbenchAI(doc, fetchFn, hostRoot) {
    const form = doc.getElementById('workbenchAIForm');
    const provider = doc.getElementById('partProvider');
    const baseUrlRow = doc.getElementById('partBaseUrlRow');
    const baseUrlInput = doc.getElementById('partBaseUrl');
    const model = doc.getElementById('partModel');
    const modelPresets = doc.getElementById('modelPresets');
    const capHint = doc.getElementById('modelCapabilityHint');
    const fallbacksInput = doc.getElementById('partFallbacks');
    const key = doc.getElementById('partKey');
    const save = doc.getElementById('saveWorkbenchAI');
    const testButton = doc.getElementById('testWorkbenchAI');
    const discoverBtn = doc.getElementById('discoverLocalModelsBtn');
    const localModelsBox = doc.getElementById('localModelsFoundBox');
    const status = doc.getElementById('workbenchAIStatus');
    const dialog = doc.getElementById('workbenchAIDialog');
    const details = doc.getElementById('modelSettings');
    const close = doc.getElementById('closeWorkbenchAI');
    const drawingReturn = doc.getElementById('drawingSettingsReturn');
    if (!form || !provider || !model || !fetchFn) return null;

    const settingsHeaders = { 'X-AIMR-AI-Settings': '1' };
    const endpoint = '/api/workbench/ai-settings';
    let catalog = DEFAULT_PROVIDERS.slice();
    let profile = null;

    const getSpec = (pid) => catalog.find((p) => p.id === pid) || null;

    function syncProviderSelectOptions() {
      const prev = provider.value;
      const opts = ['<option value="">本地解析</option>'];
      for (const spec of catalog) {
        const escId = String(spec.id).replace(/"/g, '&quot;');
        const escLbl = String(spec.label || spec.id).replace(/[<>&]/g, (c) => ({ '<': '&lt;', '>': '&gt;', '&': '&amp;' }[c]));
        opts.push(`<option value="${escId}">${escLbl}</option>`);
      }
      provider.innerHTML = opts.join('');
      if (prev && catalog.some((p) => p.id === prev)) {
        provider.value = prev;
      }
    }

    function renderPresetsAndHints() {
      const spec = getSpec(provider.value);
      if (baseUrlRow) {
        baseUrlRow.hidden = !(spec && spec.allows_custom_base_url);
      }
      if (baseUrlInput && spec && spec.allows_custom_base_url && !baseUrlInput.value.trim() && spec.default_endpoint) {
        baseUrlInput.placeholder = spec.default_endpoint;
      }
      if (key) {
        if (spec && spec.requires_api_key === false) {
          key.placeholder = `本地 ${spec.label || provider.value} 无需填写 API Key`;
        } else {
          key.placeholder = profile?.has_key && profile.provider === provider.value
            ? '留空沿用已保存的 Key' : '';
        }
      }
      if (testButton && save && !save.disabled) testButton.disabled = !provider.value;

      if (modelPresets) {
        const list = (spec && Array.isArray(spec.presets)) ? spec.presets : [];
        modelPresets.replaceChildren();
        modelPresets.hidden = !list.length;
        for (const item of list) {
          const btn = doc.createElement('button');
          btn.type = 'button';
          btn.className = 'text-link';
          btn.textContent = item.label || item.id;
          btn.dataset.modelPreset = item.id;
          btn.onclick = () => {
            if (model.disabled) return;
            model.value = item.id;
            renderCapabilityHint();
            model.focus();
          };
          modelPresets.appendChild(btn);
        }
      }
      renderCapabilityHint();
    }

    function renderCapabilityHint() {
      if (!capHint) return;
      const spec = getSpec(provider.value);
      const txt = describeProviderCapabilities(spec, model.value);
      capHint.hidden = !txt;
      capHint.textContent = txt;
    }

    function setBusy(busy) {
      for (const control of [provider, baseUrlInput, model, fallbacksInput, key, save, testButton, discoverBtn]) {
        if (control) control.disabled = busy;
      }
      if (!busy && testButton) testButton.disabled = !provider.value;
    }

    function apply(data) {
      profile = data;
      provider.value = data.provider || '';
      model.value = data.model || '';
      if (baseUrlInput) baseUrlInput.value = data.base_url || '';
      if (fallbacksInput) {
        fallbacksInput.value = Array.isArray(data.fallback_models) ? data.fallback_models.join(', ') : '';
      }
      if (key) key.value = '';
      renderPresetsAndHints();
    }

    async function load() {
      setBusy(true);
      try {
        try {
          const catResp = await fetchFn('/api/workbench/ai-providers', { cache: 'no-store' });
          if (catResp.ok) {
            const catData = await catResp.json();
            if (Array.isArray(catData.providers) && catData.providers.length) {
              catalog = catData.providers;
              syncProviderSelectOptions();
            }
          }
        } catch {
          // Keep built-in DEFAULT_PROVIDERS
        }
        const response = await fetchFn(endpoint, { headers: settingsHeaders, cache: 'no-store' });
        const data = await response.json();
        if (!response.ok) {
          if (status) status.textContent = typeof data.detail === 'string' ? data.detail : '读取 AI 设置失败。';
          return;
        }
        apply(data);
        if (status && data.has_key) {
          const fb = Array.isArray(data.fallback_models) && data.fallback_models.length
            ? `（备用：${data.fallback_models.join(' → ')}）` : '';
          status.textContent = `已启用本机保存的配置${fb}。`;
        }
      } catch {
        if (status) status.textContent = '读取 AI 设置失败。';
      } finally {
        setBusy(false);
      }
    }

    async function saveSettings() {
      const headers = { 'Content-Type': 'application/json', ...settingsHeaders };
      if (provider.value && key && key.value.trim()) headers.Authorization = 'Bearer ' + key.value.trim();
      const spec = getSpec(provider.value);
      const rawUrl = (spec && spec.allows_custom_base_url && baseUrlInput) ? baseUrlInput.value.trim() : '';
      const payload = buildSavePayload(provider.value, model.value, rawUrl, fallbacksInput ? fallbacksInput.value : '');
      setBusy(true);
      if (status) status.textContent = '正在保存…';
      try {
        const response = await fetchFn(endpoint, { method: 'PUT', headers, body: JSON.stringify(payload) });
        const data = await response.json();
        if (!response.ok) {
          if (status) status.textContent = typeof data.detail === 'string' ? data.detail : '保存失败，请检查设置。';
          return;
        }
        apply(data);
        if (status) status.textContent = data.has_key ? '已保存并应用。' : '已切换到本地解析。';
        if (hostRoot && hostRoot.workbenchEnvironment) hostRoot.workbenchEnvironment.refresh();
      } catch {
        if (status) status.textContent = '保存失败，无法连接本地工作台。';
      } finally {
        setBusy(false);
      }
    }

    async function testConnection() {
      if (!provider.value) {
        if (status) status.textContent = '请先选择 AI 服务并填写模型名称。';
        return;
      }
      const headers = { 'Content-Type': 'application/json', ...settingsHeaders };
      if (key && key.value.trim()) headers.Authorization = 'Bearer ' + key.value.trim();
      const spec = getSpec(provider.value);
      const rawUrl = (spec && spec.allows_custom_base_url && baseUrlInput) ? baseUrlInput.value.trim() : '';
      const body = JSON.stringify({
        provider: provider.value,
        model: model.value.trim(),
        base_url: rawUrl,
        check_vision: true,
      });
      setBusy(true);
      if (status) status.textContent = '正在测试文本与视觉连通（慢推理模型最多约 60 秒）…';
      try {
        const response = await fetchFn(endpoint + '/test', { method: 'POST', headers, body });
        const data = await response.json();
        if (!response.ok) {
          if (status) status.textContent = typeof data.detail === 'string' ? data.detail : '连通测试失败，请检查设置。';
          return;
        }
        const fmt = (part) => {
          if (!part) return '';
          if (part.skipped) return '纯文本模型（已跳过视觉）';
          return part.ok
            ? `正常（${(part.latency_ms / 1000).toFixed(1)}s）`
            : `失败（${part.error || '不可用'}，${(part.latency_ms / 1000).toFixed(1)}s）`;
        };
        const parts = ['文本 ' + fmt(data.text)];
        if (data.vision) parts.push('视觉 ' + fmt(data.vision));
        const errBlob = `${data.text?.error || ''} ${data.vision?.error || ''}`.toLowerCase();
        if (errBlob.includes('429') || errBlob.includes('rate_limit') || errBlob.includes('quota') || errBlob.includes('额度')) {
          parts.push('💡 云端额度受限：可点「探测本机 Ollama / LM Studio」切换离线免费模型，或直接导入外部 .STEP 离线体检出图');
        }
        if (status) status.textContent = parts.join(' · ');
      } catch {
        if (status) status.textContent = '连通测试失败，无法连接本地工作台。';
      } finally {
        setBusy(false);
      }
    }

    async function discoverLocalModels() {
      setBusy(true);
      if (status) status.textContent = '正在探测本机 Ollama (11434) 与 LM Studio (1234) 已装模型…';
      try {
        const resp = await fetchFn('/api/workbench/ai-local-models', { headers: settingsHeaders, cache: 'no-store' });
        const data = await resp.json();
        if (!resp.ok) {
          if (status) status.textContent = typeof data.detail === 'string' ? data.detail : '本机模型探测失败。';
          return null;
        }
        const found = Array.isArray(data.models) ? data.models : [];
        if (localModelsBox) {
          localModelsBox.replaceChildren();
          localModelsBox.hidden = false;
          if (found.length) {
            for (const item of found) {
              const btn = doc.createElement('button');
              btn.type = 'button';
              btn.className = 'text-link';
              btn.textContent = `⚡ ${item.provider}: ${item.label || item.id}`;
              btn.dataset.localProvider = item.provider;
              btn.dataset.localModel = item.id;
              btn.onclick = () => {
                if (provider.disabled) return;
                provider.value = item.provider;
                renderPresetsAndHints();
                model.value = item.id;
                if (baseUrlInput && item.base_url) baseUrlInput.value = item.base_url;
                if (key) key.value = '';
                renderCapabilityHint();
                if (status) status.textContent = `已选中本机离线模型 ${item.provider} / ${item.id}（免 Key），点击「保存并应用」即生效。`;
              };
              localModelsBox.appendChild(btn);
            }
          } else {
            const p = doc.createElement('span');
            p.className = 'note';
            p.textContent = data.offline_guidance || '未检测到运行中的本机 Ollama / LM Studio。';
            localModelsBox.appendChild(p);
          }
        }
        if (status) status.textContent = data.offline_guidance || `探测完成，发现 ${found.length} 个本机模型。`;
        return data;
      } catch {
        if (status) status.textContent = '本机模型探测失败，无法连接本地工作台。';
        return null;
      } finally {
        setBusy(false);
      }
    }

    let update = load();
    if (dialog) {
      for (const trigger of doc.querySelectorAll('[data-open-ai]')) {
        trigger.addEventListener('click', () => {
          if (dialog.open) return;
          if (details) details.open = true;
          if (drawingReturn) drawingReturn.hidden = trigger.id !== 'drawingConfigureAI';
          dialog.showModal();
          (provider.disabled ? close : provider)?.focus();
        });
      }
      if (close) close.onclick = () => dialog.close();
      if (drawingReturn) drawingReturn.onclick = () => dialog.close();
    }
    provider.addEventListener('change', renderPresetsAndHints);
    model.addEventListener('input', renderCapabilityHint);
    if (testButton) {
      testButton.addEventListener('click', () => {
        if (!testButton.disabled) update = testConnection();
      });
    }
    if (discoverBtn) {
      discoverBtn.addEventListener('click', () => {
        if (!discoverBtn.disabled) update = discoverLocalModels();
      });
    }
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      if (save && !save.disabled) update = saveSettings();
    });

    const controller = {
      async headers(payload) {
        await update;
        if (!provider.value) return;
        const spec = getSpec(provider.value);
        payload.provider = provider.value;
        payload.model = model.value.trim();
        const rawUrl = (spec && spec.allows_custom_base_url && baseUrlInput) ? baseUrlInput.value.trim() : '';
        if (rawUrl) payload.base_url = rawUrl;
        const fbs = parseFallbackModels(fallbacksInput ? fallbacksInput.value : '', payload.model);
        if (fbs.length) payload.fallback_models = fbs;
        if (key && key.value.trim()) return { Authorization: 'Bearer ' + key.value.trim() };
        if (spec && spec.requires_api_key === false) return { Authorization: 'Bearer ' + (provider.value || 'ollama') };
        if (profile?.has_key && profile.provider === payload.provider && profile.model === payload.model) {
          return settingsHeaders;
        }
      },
      saveSettings,
      testConnection,
      discoverLocalModels,
      reload: load,
    };
    if (hostRoot) hostRoot.workbenchAI = controller;
    return controller;
  }

  return {
    DEFAULT_PROVIDERS,
    parseFallbackModels,
    buildSavePayload,
    describeProviderCapabilities,
    mountWorkbenchAI,
  };
});
