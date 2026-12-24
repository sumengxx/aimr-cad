(function () {
  'use strict';

  const BEARING_HINT_RE = /(?:轴承|bearing)/i;
  const BEARING_CODE_RE = /\b(6[0-9]{3})(?:[- /]?(?:2RS1?|RS|2RZ|RZ|2Z|ZZ|Z))?\b/i;

  const FIELD_SPECS = {
    bearing: [
      {key: 'code', label: '轴承型号（如 6206 / 6212 / 6308）', type: 'text', placeholder: '6212', datalist: 'wizardBearingCodes'},
      {key: 'd', label: '自定义内径 d（可选，mm）', type: 'number', placeholder: '留空则按型号查表'},
      {key: 'D', label: '自定义外径 D（可选，mm）', type: 'number', placeholder: '留空则按型号查表'},
      {key: 'B', label: '自定义宽度 B（可选，mm）', type: 'number', placeholder: '留空则按型号查表'},
    ],
    stepped_shaft: [
      {key: 'name', label: '零件名称', type: 'text'},
      {key: 'd1', label: '第 1 段直径 Ø (mm)', type: 'number'},
      {key: 'l1', label: '第 1 段长度 (mm)', type: 'number'},
      {key: 'd2', label: '第 2 段直径 Ø (mm)', type: 'number'},
      {key: 'l2', label: '第 2 段长度 (mm)', type: 'number'},
      {key: 'd3', label: '第 3 段直径 Ø (mm)', type: 'number'},
      {key: 'l3', label: '第 3 段长度 (mm)', type: 'number'},
    ],
    flanged_bushing: [
      {key: 'name', label: '零件名称', type: 'text'},
      {key: 'flange_d', label: '法兰外径 Ø (mm)', type: 'number'},
      {key: 'flange_t', label: '法兰厚度 (mm)', type: 'number'},
      {key: 'body_d', label: '筒体外径 Ø (mm)', type: 'number'},
      {key: 'body_l', label: '筒体长度 (mm)', type: 'number'},
      {key: 'bore_d', label: '中心孔径 Ø (mm)', type: 'number'},
    ],
    keyed_hub: [
      {key: 'name', label: '零件名称', type: 'text'},
      {key: 'outer_d', label: '轮毂外径 Ø (mm)', type: 'number'},
      {key: 'length', label: '轮毂长度 (mm)', type: 'number'},
      {key: 'bore_d', label: '轴孔直径 Ø (mm)', type: 'number'},
      {key: 'key_w', label: '键槽宽度 b (mm)', type: 'number'},
      {key: 'key_depth', label: '键槽深度 t2 (mm)', type: 'number'},
    ],
    ribbed_bracket: [
      {key: 'name', label: '零件名称', type: 'text'},
      {key: 'width', label: '支座宽度 (mm)', type: 'number'},
      {key: 'base_len', label: '底板长度 (mm)', type: 'number'},
      {key: 'base_t', label: '底板厚度 (mm)', type: 'number'},
      {key: 'wall_h', label: '立板高度 (mm)', type: 'number'},
      {key: 'wall_t', label: '立板厚度 (mm)', type: 'number'},
      {key: 'hole_spec', label: '安装孔规格', type: 'select', options: ['M4', 'M5', 'M6', 'M8', 'M10', 'M12']},
      {key: 'hole_span', label: '两孔中心距 (mm)', type: 'number'},
    ],
  };

  const DEFAULT_VALUES = {
    bearing: {code: '6212', d: '', D: '', B: ''},
    stepped_shaft: {name: '三段阶梯轴', d1: 40, l1: 25, d2: 30, l2: 45, d3: 20, l3: 30},
    flanged_bushing: {name: '带法兰轴套', flange_d: 56, flange_t: 8, body_d: 36, body_l: 28, bore_d: 20},
    keyed_hub: {name: '带键槽轮毂', outer_d: 60, length: 36, bore_d: 25, key_w: 8, key_depth: 3.3},
    ribbed_bracket: {name: 'L型安装支座', width: 80, base_len: 64, base_t: 10, wall_h: 48, wall_t: 10, hole_spec: 'M8', hole_span: 48},
  };

  function detectBearingCode(text) {
    const raw = String(text || '');
    if (!BEARING_HINT_RE.test(raw)) return null;
    const match = raw.match(BEARING_CODE_RE);
    return match ? match[1] : '';
  }

  function filterHistoryParts(parts, query) {
    const tokens = String(query || '').trim().toLowerCase().split(/\s+/).filter(Boolean);
    const list = Array.isArray(parts) ? parts : [];
    if (!tokens.length) return list;
    return list.filter(part => {
      const hay = String(part?.name || '').toLowerCase();
      return tokens.every(token => hay.includes(token));
    });
  }

  function formatTime(ts) {
    if (!Number.isFinite(ts) || ts <= 0) return '';
    const d = new Date(ts * 1000);
    if (Number.isNaN(d.getTime())) return '';
    const pad = n => String(n).padStart(2, '0');
    return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function mount(doc) {
    const byId = id => doc.getElementById(id);
    const details = byId('standardPartWizard');
    const kindSel = byId('wizardKind');
    const fieldsHost = byId('wizardFields');
    const noteEl = byId('wizardNote');
    const statusEl = byId('wizardStatus');
    const suggestEl = byId('wizardSuggestions');
    const genBtn = byId('wizardGenerate');
    const historyDetails = byId('partHistorySection');
    const historyFilter = byId('partHistoryFilter');
    const historyRefresh = byId('partHistoryRefresh');
    const historyStatus = byId('partHistoryStatus');
    const historyList = byId('partHistoryList');
    if (!details || !kindSel || !fieldsHost || !genBtn) return null;

    let catalog = null;
    let bearingMap = new Map();
    let historyParts = [];
    let historyLoaded = false;
    const valuesByKind = structuredClone(DEFAULT_VALUES);

    function el(tag, text, className) {
      const node = doc.createElement(tag);
      if (text) node.textContent = text;
      if (className) node.className = className;
      return node;
    }

    function setSuggestions(codes) {
      if (!suggestEl) return;
      suggestEl.replaceChildren();
      if (!Array.isArray(codes) || !codes.length) {
        suggestEl.hidden = true;
        return;
      }
      suggestEl.hidden = false;
      suggestEl.append(el('span', '快速改选标准型号：', 'note'));
      for (const code of codes) {
        const info = bearingMap.get(code);
        const label = info ? `${code} (Ø${info.d}×Ø${info.D}×${info.B})` : code;
        const btn = el('button', label, 'text-link');
        btn.type = 'button';
        btn.onclick = () => {
          valuesByKind.bearing.code = code;
          valuesByKind.bearing.d = '';
          valuesByKind.bearing.D = '';
          valuesByKind.bearing.B = '';
          renderFields();
          generate();
        };
        suggestEl.append(btn);
      }
    }

    function updateBearingHint() {
      if (kindSel.value !== 'bearing') {
        setSuggestions([]);
        return;
      }
      const raw = String(valuesByKind.bearing.code || '').trim().toUpperCase().replace(/[^0-9]/g, '').slice(0, 4);
      const info = bearingMap.get(raw);
      if (info) {
        statusEl.textContent = `GB/T 276-2013 查表命中 ${info.code}：内径 Ø${info.d} × 外径 Ø${info.D} × 宽 ${info.B} mm（包络件）。`;
        setSuggestions([]);
      } else if (raw.length === 4) {
        const suffix = raw.slice(2);
        const cands = ['60', '62', '63'].map(s => s + suffix).filter(c => bearingMap.has(c));
        statusEl.textContent = cands.length
          ? `标准表未收录 ${raw}，常见同内径标准型号见下方，或填入自定义 d/D/B。`
          : `标准表未收录 ${raw}，可改选常见 60xx/62xx/63xx 型号或填入自定义 d/D/B。`;
        setSuggestions(cands);
      } else {
        statusEl.textContent = '';
        setSuggestions([]);
      }
    }

    async function ensureCatalog() {
      if (catalog) return catalog;
      try {
        const res = await fetch('/api/workbench/standard-parts/catalog');
        if (!res.ok) return null;
        catalog = await res.json();
        bearingMap = new Map((catalog.bearings || []).map(row => [row.code, row]));
        let datalist = byId('wizardBearingCodes');
        if (!datalist) {
          datalist = el('datalist');
          datalist.id = 'wizardBearingCodes';
          details.append(datalist);
        }
        datalist.replaceChildren(...(catalog.bearings || []).map(row => {
          const opt = el('option');
          opt.value = row.code;
          opt.label = `Ø${row.d} × Ø${row.D} × ${row.B} mm`;
          return opt;
        }));
        renderFields();
      } catch {
        // Fallback defaults still work offline if catalog request fails transiently.
      }
      return catalog;
    }

    function renderFields() {
      const kind = kindSel.value;
      const specList = FIELD_SPECS[kind] || [];
      const vals = valuesByKind[kind] || (valuesByKind[kind] = {});
      const meta = (catalog?.wizards || []).find(w => w.id === kind);
      if (noteEl) noteEl.textContent = meta?.note || '';
      fieldsHost.replaceChildren();
      for (const spec of specList) {
        const label = el('label', spec.label);
        let control;
        if (spec.type === 'select') {
          control = el('select');
          for (const optVal of spec.options || []) {
            const opt = el('option', optVal);
            opt.value = optVal;
            control.append(opt);
          }
          control.value = vals[spec.key] ?? spec.options?.[0] ?? '';
          control.onchange = () => { vals[spec.key] = control.value; };
        } else {
          control = el('input');
          control.type = spec.type || 'text';
          if (spec.type === 'number') control.step = 'any';
          if (spec.placeholder) control.placeholder = spec.placeholder;
          if (spec.datalist) control.setAttribute('list', spec.datalist);
          control.value = vals[spec.key] ?? '';
          control.addEventListener('input', () => {
            vals[spec.key] = spec.type === 'number' ? control.value : control.value;
            if (kind === 'bearing' && spec.key === 'code') updateBearingHint();
          });
        }
        label.append(control);
        fieldsHost.append(label);
      }
      updateBearingHint();
    }

    async function generate() {
      const kind = kindSel.value;
      const params = {...(valuesByKind[kind] || {})};
      genBtn.disabled = true;
      statusEl.textContent = '正在生成参数化 Schema v2 特征树…';
      try {
        const res = await fetch('/api/workbench/standard-parts/generate', {
          method: 'POST',
          headers: {'Content-Type': 'application/json', 'X-AIMR-AI-Settings': '1'},
          body: JSON.stringify({kind, params}),
        });
        const data = await res.json();
        if (!res.ok) {
          const detail = data?.detail;
          const msg = typeof detail === 'string' ? detail : (detail?.message || '参数校验未通过。');
          statusEl.textContent = msg;
          setSuggestions(Array.isArray(detail?.suggestions) ? detail.suggestions : []);
          return false;
        }
        setSuggestions([]);
        const instrText = JSON.stringify(data.instruction, null, 2);
        if (typeof window.updateInstructionText === 'function') {
          window.updateInstructionText(instrText);
        } else {
          const instr = byId('instr');
          if (instr) {
            instr.value = instrText;
            instr.dispatchEvent(new Event('input', {bubbles: true}));
          }
        }
        const notes = Array.isArray(data.notes) && data.notes.length ? ' ' + data.notes.join(' ') : '';
        statusEl.textContent = `已生成：${data.summary}。${notes}`;
        if (typeof window.show === 'function') {
          window.show(`参数向导已生成「${data.instruction.name}」并同步 2D 预览，可直接点 SolidWorks 建模。`, data.compliance_text);
        }
        return true;
      } catch (err) {
        statusEl.textContent = '生成失败：' + (err?.message || '网络异常');
        return false;
      } finally {
        genBtn.disabled = false;
      }
    }

    function renderHistory() {
      if (!historyList) return;
      const filtered = filterHistoryParts(historyParts, historyFilter?.value || '');
      historyList.replaceChildren();
      if (!filtered.length) {
        historyList.append(el('p', historyParts.length ? '没有匹配该关键字的历史零件。' : '暂无已验收的自由零件历史版本。', 'action-hint'));
        return;
      }
      for (const part of filtered) {
        const card = el('details', '', 'assembly-builder-card');
        const ts = formatTime(part.updated);
        card.append(el('summary', `${part.name} · ${part.latest_version}（共 ${part.version_count} 版${ts ? ' · ' + ts : ''}）`));
        const ul = el('ul', '', 'part-history-versions');
        for (const ver of part.versions || []) {
          const li = el('li');
          const meta = [
            ver.version,
            ver.feature_count != null ? `${ver.feature_count} 特征` : null,
            ver.validation_ok === true ? '验收通过' : (ver.validation_ok === false ? '待复核' : null),
            formatTime(ver.updated),
          ].filter(Boolean).join(' · ');
          li.append(el('span', meta + ' '));
          const loadBtn = el('button', '载入到工坊', 'text-link');
          loadBtn.type = 'button';
          loadBtn.onclick = () => loadHistoryVersion(part.name, ver.version);
          li.append(loadBtn);
          if (ver.has_sldprt && ver.sldprt_url) {
            const dl = el('a', '下载 SLDPRT', 'text-link');
            dl.href = ver.sldprt_url;
            dl.download = '';
            dl.style.marginLeft = '8px';
            li.append(dl);
          }
          ul.append(li);
        }
        card.append(ul);
        historyList.append(card);
      }
    }

    async function loadHistory() {
      if (!historyStatus || !historyList) return;
      historyStatus.textContent = '正在读取历史版本快照…';
      try {
        const res = await fetch('/api/workbench/part-history');
        if (!res.ok) throw new Error('HTTP ' + res.status);
        const data = await res.json();
        historyParts = Array.isArray(data.parts) ? data.parts : [];
        historyLoaded = true;
        historyStatus.textContent = `共发现 ${historyParts.length} 个历史零件（按最近构建排序）。`;
        renderHistory();
      } catch (err) {
        historyStatus.textContent = '读取历史版本失败：' + (err?.message || '网络异常');
      }
    }

    async function loadHistoryVersion(partName, version) {
      if (!historyStatus) return;
      historyStatus.textContent = `正在载入 ${partName} ${version}…`;
      try {
        const url = `/api/workbench/part-history/${encodeURIComponent(partName)}/${encodeURIComponent(version)}`;
        const res = await fetch(url);
        const data = await res.json();
        if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'HTTP ' + res.status);
        const text = JSON.stringify(data.instruction, null, 2);
        if (typeof window.updateInstructionText === 'function') {
          window.updateInstructionText(text);
        } else {
          const instr = byId('instr');
          if (instr) {
            instr.value = text;
            instr.dispatchEvent(new Event('input', {bubbles: true}));
          }
        }
        historyStatus.textContent = `已载入 ${partName} ${version} 到特征树，可修改参数后重新建模。`;
        if (typeof window.show === 'function') {
          window.show(`已从历史快照恢复「${partName} ${version}」，可改参或直接重新建模。`);
        }
      } catch (err) {
        historyStatus.textContent = '载入失败：' + (err?.message || '网络异常');
      }
    }

    function tryHandleHandoff(text, {autoGenerate = false} = {}) {
      const code = detectBearingCode(text);
      if (code === null) return false;
      details.open = true;
      kindSel.value = 'bearing';
      valuesByKind.bearing = {code: code || '6212', d: '', D: '', B: ''};
      ensureCatalog().then(() => {
        renderFields();
        if (autoGenerate && code) generate();
      });
      return true;
    }

    kindSel.onchange = () => {
      statusEl.textContent = '';
      setSuggestions([]);
      renderFields();
    };
    genBtn.onclick = generate;
    details.addEventListener('toggle', () => { if (details.open) ensureCatalog(); });
    if (historyRefresh) historyRefresh.onclick = loadHistory;
    if (historyFilter) historyFilter.addEventListener('input', renderHistory);
    if (historyDetails) {
      historyDetails.addEventListener('toggle', () => {
        if (historyDetails.open && !historyLoaded) loadHistory();
      });
    }

    renderFields();
    return {ensureCatalog, generate, loadHistory, loadHistoryVersion, tryHandleHandoff};
  }

  const api = {detectBearingCode, filterHistoryParts, mount};
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (typeof window !== 'undefined') {
    window.partWizard = mount(document) || api;
    window.partWizardApi = api;
  }
})();
