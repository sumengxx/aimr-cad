(function (root, factory) {
  const api = factory();
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (root) root.workbenchCaseDesign = api;
}(typeof globalThis !== 'undefined' ? globalThis : this, () => {
  'use strict';

  const HDR = {'X-AIMR-AI-Settings': '1'};

  function parseNumberList(raw) {
    if (Array.isArray(raw)) {
      return raw.map(Number).filter(n => Number.isFinite(n));
    }
    const str = String(raw ?? '').trim();
    if (!str) return [];
    const out = [];
    for (const part of str.split(/[,，;\s]+/)) {
      const s = part.trim();
      if (!s) continue;
      const n = Number(s);
      if (Number.isFinite(n) && !out.includes(n)) out.push(n);
    }
    return out;
  }

  function formatOverridePairs(overrides) {
    if (!overrides || typeof overrides !== 'object') return '-';
    return Object.entries(overrides).map(([k, v]) => `${k}=${v}`).join(', ');
  }

  function summarizeCandidateStatus(cand) {
    const geom = String(cand?.geometry_status || 'planned');
    const ana = String(cand?.analytical_precheck_status || 'unknown');
    const mech = String(cand?.mechanical_status || 'not_run');
    const geomMap = {
      planned: {text: '几何: 待真机建模', tone: 'neutral'},
      passed: {text: '几何: 真机已验收', tone: 'ok'},
      failed: {text: '几何: 真机未通过', tone: 'bad'},
      rejected: {text: '几何: 已拒绝', tone: 'bad'},
    };
    const anaMap = {
      passed: {text: '解析初算: 通过', tone: 'ok'},
      failed: {text: '解析初算: 未通过', tone: 'bad'},
    };
    const mechMap = {
      not_run: {text: '独立FEA: 未运行', tone: 'warn'},
      unverified: {text: '独立FEA: 未收敛/待核验', tone: 'warn'},
      stale: {text: '独立FEA: 已失效(变更)', tone: 'bad'},
      failed: {text: '独立FEA: 不合格', tone: 'bad'},
      passed: {text: '独立FEA: 已验收', tone: 'ok'},
    };
    return {
      geometry: geomMap[geom] || {text: `几何: ${geom}`, tone: 'neutral'},
      analytical: anaMap[ana] || {text: `解析: ${ana}`, tone: 'neutral'},
      mechanical: mechMap[mech] || {text: `FEA: ${mech}`, tone: 'warn'},
      engineeringAccepted: Boolean(cand?.engineering_accepted),
    };
  }

  function summarizeFeaAudit(aud) {
    if (!aud || typeof aud !== 'object') {
      return {
        tone: 'warn',
        statusText: '尚未运行独立 3D FEA',
        accepted: false,
        converged: false,
        convergenceText: '-',
      };
    }
    const st = String(aud.mechanical_status || 'not_run');
    const toneMap = {passed: 'ok', failed: 'bad', stale: 'bad', unverified: 'warn', not_run: 'warn'};
    const labelMap = {
      passed: '独立 3D FEA 验收通过 (engineering_accepted=true)',
      failed: '独立 3D FEA 校核未通过 (强度/刚度不足)',
      stale: 'FEA 证据已失效 (模型/材料/载荷已变更)',
      unverified: 'FEA 未收敛或证据不完整',
      not_run: '尚未运行 FEA',
    };
    const dispChg = aud.disp_change_pct;
    const stressChg = aud.stress_change_pct;
    const convStr = (dispChg != null || stressChg != null)
      ? `位移变化 ${dispChg ?? '-'}% · 应力变化 ${stressChg ?? '-'}% (${aud.mesh_converged ? '已收敛 ≤2%' : '未收敛'})`
      : (aud.mesh_converged ? '已声明网格收敛' : '未收敛');
    return {
      tone: toneMap[st] || 'warn',
      statusText: labelMap[st] || st,
      accepted: Boolean(aud.engineering_accepted),
      converged: Boolean(aud.mesh_converged),
      convergenceText: convStr,
    };
  }

  function summarizeModalAnalysis(ma) {
    if (!ma || typeof ma !== 'object' || !Array.isArray(ma.modes) || !ma.modes.length) {
      return {available: false, passed: true, tone: 'neutral', text: '-'};
    }
    const passed = ma.modal_passed !== false;
    const freqList = ma.modes.map(m => `f${m.mode}=${m.freq_hz}Hz(${m.dominant_axis})`).join(' / ');
    const excNote = ma.excitation_hz ? ` · 激励 ${ma.excitation_hz}Hz (${ma.resonance_ratio ?? '-'}x)` : '';
    return {
      available: true,
      passed,
      tone: passed ? 'ok' : 'bad',
      text: `${freqList}${excNote}`,
    };
  }

  function summarizeFeaRedesign(rh) {
    if (!rh || typeof rh !== 'object' || !Array.isArray(rh.iterations) || !rh.iterations.length) {
      return {available: false, tone: 'neutral', badge: '-'};
    }
    const st = String(rh.status || 'unknown');
    if (st === 'passed' && rh.converged_to_accepted) {
      return {
        available: true,
        tone: 'ok',
        badge: `3D FEA 闭环自动优化通过（第 ${rh.iterations_executed} 轮放行 ${rh.accepted_candidate_id}）`,
      };
    }
    if (st === 'infeasible_after_fea') {
      return {
        available: true,
        tone: 'bad',
        badge: `包络/质量上限内无 3D FEA 可行升规解（已执行 ${rh.iterations_executed} 轮，拒绝静默降标）`,
      };
    }
    return {
      available: true,
      tone: 'warn',
      badge: `达到最大自动改模轮次（${rh.iterations_executed}/${rh.max_iterations} 轮）`,
    };
  }

  function buildPlanRequestFromValues(caseDef, values) {
    const iface = {};
    for (const f of (caseDef.interface_fields || [])) {
      const raw = values.interface?.[f.key];
      if (raw !== undefined && raw !== '') {
        iface[f.key] = f.type === 'number' ? Number(raw) : String(raw);
      }
    }
    const variants = {};
    for (const f of (caseDef.variant_fields || [])) {
      const list = parseNumberList(values.variants?.[f.key]);
      if (list.length) variants[f.key] = list;
    }
    const loads = {};
    for (const f of (caseDef.load_fields || [])) {
      const raw = values.loads?.[f.key];
      if (raw !== undefined && raw !== '' && Number.isFinite(Number(raw))) {
        loads[f.key] = Number(raw);
      }
    }
    const limits = {};
    for (const f of (caseDef.limit_fields || [])) {
      const raw = values.limits?.[f.key];
      if (raw !== undefined && raw !== '' && Number.isFinite(Number(raw))) {
        limits[f.key] = Number(raw);
      }
    }
    const envelope = {};
    for (const key of ['max_x_mm', 'max_y_mm', 'max_z_mm']) {
      const raw = values.envelope?.[key];
      if (raw !== undefined && raw !== '' && Number.isFinite(Number(raw))) {
        envelope[key] = Number(raw);
      }
    }
    return {
      task_name: String(values.task_name || caseDef.title || '工程案例设计任务').trim(),
      case_id: caseDef.id,
      function: caseDef.function,
      material_id: String(values.material_id || caseDef.default_material || '45_QT'),
      ranking_mode: String(values.ranking_mode || 'min_mass'),
      interface: iface,
      variants,
      loads,
      limits,
      envelope,
    };
  }

  function esc(str) {
    return String(str ?? '').replace(/[&<>"']/g, c => (
      {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]
    ));
  }

  function mount(deps) {
    const doc = deps.document;
    const $ = id => doc.getElementById(id);
    const state = {
      library: null,
      activeCaseId: null,
      currentPlan: null,
      busy: false,
    };

    function setStatus(msg, isError = false) {
      const el = $('caseDesignStatus');
      if (!el) return;
      el.textContent = msg;
      el.dataset.tone = isError ? 'bad' : 'info';
    }

    async function apiJson(url, opts = {}) {
      const headers = {...HDR, ...(opts.headers || {})};
      if (opts.body && !headers['Content-Type']) headers['Content-Type'] = 'application/json';
      const resp = await fetch(url, {...opts, headers});
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        const detail = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail || data);
        throw new Error(detail || `HTTP ${resp.status}`);
      }
      return data;
    }

    function allSelectableCases() {
      return [
        ...(state.library?.builtin_cases || []),
        ...(state.library?.custom_parametric_cases || []),
      ];
    }

    function getCaseById(cid) {
      return allSelectableCases().find(c => c.id === cid) || null;
    }

    function getMaterialById(mid) {
      return (state.library?.materials || []).find(m => m.id === mid) || null;
    }

    function renderMaterialHint() {
      const sel = $('caseMaterialSelect');
      const hint = $('caseMaterialHint');
      if (!sel || !hint) return;
      const mat = getMaterialById(sel.value);
      if (!mat) {
        hint.textContent = '';
        return;
      }
      const brittle = mat.ductile ? '' : ' ⚠️ 脆性材料：抗拉/冲击工况需谨慎！';
      hint.textContent = `${mat.standard} · E=${mat.E_gpa} GPa · 屈服=${mat.yield_mpa} MPa · ρ=${mat.density_kg_m3} kg/m³${brittle}`;
    }

    function renderCaseCards() {
      const host = $('casePresetCards');
      if (!host || !state.library) return;
      host.replaceChildren();
      for (const c of allSelectableCases()) {
        const btn = doc.createElement('button');
        btn.type = 'button';
        btn.className = 'case-preset-card' + (c.id === state.activeCaseId ? ' active' : '');
        btn.dataset.caseId = c.id;
        const badgeText = c.origin === 'user_registered'
          ? '自定义参变'
          : (c.kind === 'assembly' ? '多件装配+运动' : '单件');
        const badgeCls = c.kind === 'assembly' ? 'badge-asm' : 'badge-part';
        btn.innerHTML = `
          <div class="case-preset-head">
            <strong>${esc(c.title)}</strong>
            <span class="case-badge ${badgeCls}">${esc(badgeText)}</span>
          </div>
          <p>${esc(c.function_label)}</p>
          <small>${esc(c.source)}</small>
        `;
        btn.addEventListener('click', () => selectCase(c.id));
        host.append(btn);
      }
    }

    function selectCase(cid) {
      const c = getCaseById(cid);
      if (!c) return;
      state.activeCaseId = cid;
      renderCaseCards();
      if ($('caseTaskName')) $('caseTaskName').value = `${c.title} · 方案比选`;
      if ($('caseMaterialSelect')) {
        $('caseMaterialSelect').value = c.default_material || '45_QT';
        renderMaterialHint();
      }
      if ($('caseSummaryNote')) {
        $('caseSummaryNote').textContent = `${c.summary}（适用边界：${(c.limitations || []).join(' ')}）`;
      }
      if ($('caseDrawAssemblyWrap')) {
        $('caseDrawAssemblyWrap').hidden = c.kind !== 'assembly';
      }
      if ($('caseDrawPartWrap')) {
        $('caseDrawPartWrap').hidden = c.kind === 'assembly';
      }

      // Dynamic interface fields
      const ifaceHost = $('caseInterfaceFields');
      if (ifaceHost) {
        ifaceHost.replaceChildren();
        for (const f of (c.interface_fields || [])) {
          const wrap = doc.createElement('label');
          wrap.className = 'case-field';
          const defVal = c.default_interface?.[f.key] ?? '';
          if (f.type === 'select') {
            const opts = (f.options || []).map(o => `<option value="${esc(o)}"${String(o) === String(defVal) ? ' selected' : ''}>${esc(o)}</option>`).join('');
            wrap.innerHTML = `<span>${esc(f.label)}</span><select data-case-iface="${esc(f.key)}">${opts}</select>`;
          } else {
            wrap.innerHTML = `<span>${esc(f.label)}${f.unit ? ` (${esc(f.unit)})` : ''}</span><input type="number" step="any" data-case-iface="${esc(f.key)}" value="${esc(defVal)}">`;
          }
          ifaceHost.append(wrap);
        }
      }

      // Dynamic variant fields
      const varHost = $('caseVariantFields');
      if (varHost) {
        varHost.replaceChildren();
        for (const f of (c.variant_fields || [])) {
          const wrap = doc.createElement('label');
          wrap.className = 'case-field';
          const arr = c.default_variants?.[f.key] || [];
          wrap.innerHTML = `<span>${esc(f.label)}${f.unit ? ` (${esc(f.unit)})` : ''}</span><input type="text" data-case-var="${esc(f.key)}" value="${esc(arr.join(', '))}" placeholder="逗号分隔数字，如 8, 10, 12">`;
          varHost.append(wrap);
        }
      }

      // Dynamic load fields
      const loadHost = $('caseLoadFields');
      if (loadHost) {
        loadHost.replaceChildren();
        for (const f of (c.load_fields || [])) {
          const wrap = doc.createElement('label');
          wrap.className = 'case-field';
          const defVal = c.default_loads?.[f.key] ?? '';
          wrap.innerHTML = `<span>${esc(f.label)}${f.unit ? ` (${esc(f.unit)})` : ''}</span><input type="number" step="any" data-case-load="${esc(f.key)}" value="${esc(defVal)}">`;
          loadHost.append(wrap);
        }
      }

      // Dynamic limit fields
      const limHost = $('caseLimitFields');
      if (limHost) {
        limHost.replaceChildren();
        for (const f of (c.limit_fields || [])) {
          const wrap = doc.createElement('label');
          wrap.className = 'case-field';
          const defVal = c.default_limits?.[f.key] ?? '';
          wrap.innerHTML = `<span>${esc(f.label)}${f.unit ? ` (${esc(f.unit)})` : ''}</span><input type="number" step="any" data-case-limit="${esc(f.key)}" value="${esc(defVal)}">`;
          limHost.append(wrap);
        }
      }

      // Envelope
      const env = c.default_envelope || {};
      if ($('caseEnvMaxX')) $('caseEnvMaxX').value = env.max_x_mm ?? '';
      if ($('caseEnvMaxY')) $('caseEnvMaxY').value = env.max_y_mm ?? '';
      if ($('caseEnvMaxZ')) $('caseEnvMaxZ').value = env.max_z_mm ?? '';
    }

    function collectFormRequest() {
      const c = getCaseById(state.activeCaseId);
      if (!c) throw new Error('请先选择一个工程案例族。');
      const values = {
        task_name: $('caseTaskName')?.value,
        material_id: $('caseMaterialSelect')?.value,
        ranking_mode: $('caseRankingMode')?.value,
        interface: {},
        variants: {},
        loads: {},
        limits: {},
        envelope: {
          max_x_mm: $('caseEnvMaxX')?.value,
          max_y_mm: $('caseEnvMaxY')?.value,
          max_z_mm: $('caseEnvMaxZ')?.value,
        },
      };
      doc.querySelectorAll('[data-case-iface]').forEach(el => { values.interface[el.dataset.caseIface] = el.value; });
      doc.querySelectorAll('[data-case-var]').forEach(el => { values.variants[el.dataset.caseVar] = el.value; });
      doc.querySelectorAll('[data-case-load]').forEach(el => { values.loads[el.dataset.caseLoad] = el.value; });
      doc.querySelectorAll('[data-case-limit]').forEach(el => { values.limits[el.dataset.caseLimit] = el.value; });
      return buildPlanRequestFromValues(c, values);
    }

    function renderPlan(plan) {
      state.currentPlan = plan;
      const box = $('caseResultSection');
      if (!box) return;
      box.hidden = false;

      const s = plan.summary || {};
      const sc = plan.source_case || {};
      const planMech = String(plan.mechanical_status || 'not_run');
      const planMechTone = planMech === 'passed' ? 'ok' : (planMech === 'failed' || planMech === 'stale' ? 'bad' : 'warn');
      if ($('caseResultHeader')) {
        $('caseResultHeader').innerHTML = `
          <div class="case-summary-bar">
            <span><strong>设计编号</strong>：<code>${esc(plan.design_id)}</code></span>
            <span><strong>已评估</strong>：${s.total_evaluated ?? 0} 个候选（可行 <strong>${s.feasible_count ?? 0}</strong> / 拒绝对照 <strong>${s.rejected_count ?? 0}</strong> / Pareto <strong>${s.pareto_count ?? 0}</strong>）</span>
            <span><strong>推荐首选</strong>：<code>${esc(s.recommended_candidate_id || '无')}</code></span>
            <span class="case-pill tone-${planMechTone}">力学状态：${esc(planMech)}${plan.engineering_accepted ? ' · 已工程放行' : ''}</span>
          </div>
          <p class="note" style="margin:6px 0 0">${esc(plan.scope_notice || '')}</p>
        `;
      }

      if ($('caseDeliveryZipLink')) {
        $('caseDeliveryZipLink').href = `/api/workbench/case-designs/${encodeURIComponent(plan.design_id)}/delivery-zip`;
      }
      if ($('caseBatchBuildBtn')) {
        $('caseBatchBuildBtn').disabled = state.busy || !(plan.candidates || []).length;
      }
      if ($('caseReportMdLink')) {
        $('caseReportMdLink').href = `/api/workbench/case-designs/${encodeURIComponent(plan.design_id)}/report?format=md`;
      }
      if ($('caseReportJsonLink')) {
        $('caseReportJsonLink').href = `/api/workbench/case-designs/${encodeURIComponent(plan.design_id)}/report?format=json`;
      }

      // Applicability matrix
      const appBody = $('caseApplicabilityBody');
      if (appBody) {
        appBody.replaceChildren();
        for (const row of (plan.applicability_matrix || [])) {
          const tr = doc.createElement('tr');
          const verdict = row.selected ? '★ 选用' : (row.applicable ? '适用' : '排除');
          const reason = (row.reasons?.length ? row.reasons : (row.warnings?.length ? row.warnings : ['功能、接口与边界匹配'])).join('；');
          tr.innerHTML = `
            <td><code>${esc(row.case_id)}</code></td>
            <td>${esc(row.title)}</td>
            <td>${row.kind === 'assembly' ? '装配体' : '单件'}</td>
            <td><span class="case-pill ${row.selected ? 'tone-ok' : (row.applicable ? 'tone-neutral' : 'tone-bad')}">${esc(verdict)}</span></td>
            <td>${esc(reason)}</td>
          `;
          appBody.append(tr);
        }
      }

      // Feasible candidates comparison table
      const candBody = $('caseCandidatesBody');
      const gallery = $('caseViewsGallery');
      const feaSelect = $('caseFeaCandidateSelect');
      if (candBody) candBody.replaceChildren();
      if (gallery) gallery.replaceChildren();
      if (feaSelect) feaSelect.replaceChildren();

      const cands = plan.candidates || [];
      if (!cands.length && candBody) {
        candBody.innerHTML = '<tr><td colspan="9" class="note">当前约束与载荷条件下无可行候选，请查看下方「被拒绝对照」并放宽空间或调高设计变量上限。</td></tr>';
      }

      let builtViewCount = 0;
      for (const c of cands) {
        const a = c.analysis || {};
        const nb = c.native_build;
        const st = summarizeCandidateStatus(c);

        if (feaSelect) {
          const opt = doc.createElement('option');
          opt.value = c.id;
          opt.textContent = `${c.id} (${formatOverridePairs(c.overrides)})${nb?.ok ? ' · 已真机建模' : ''}`;
          feaSelect.append(opt);
        }

        const extraLines = [];
        if (a.max_deflection_mm !== undefined) extraLines.push(`挠度 ${a.max_deflection_mm} mm`);
        if (a.twist_deg_per_m !== undefined) extraLines.push(`扭角 ${a.twist_deg_per_m}°/m`);
        if (a.bearing_pressure_mpa !== undefined) extraLines.push(`比压 ${a.bearing_pressure_mpa} MPa`);
        if (a.kt_estimate?.kt) extraLines.push(`Kt≈${a.kt_estimate.kt} (峰值≈${a.peak_stress_est_mpa} MPa)`);
        if (a.fit_check?.limit_clearance_mm?.diametral) {
          const [lo, hi] = a.fit_check.limit_clearance_mm.diametral;
          extraLines.push(`${a.fit_check.fit_code}: [${(lo * 1000).toFixed(0)}, ${(hi * 1000).toFixed(0)}] μm`);
        }
        if (a.housing_fit_check?.limit_clearance_mm?.diametral) {
          const [lo, hi] = a.housing_fit_check.limit_clearance_mm.diametral;
          extraLines.push(`座 ${a.housing_fit_check.fit_code}: [${(lo * 1000).toFixed(0)}, ${(hi * 1000).toFixed(0)}] μm`);
        }

        let nativeHtml = '<span class="note">待真机建模</span>';
        if (nb) {
          const dlLinks = [];
          const baseDl = `/api/workbench/case-designs/${encodeURIComponent(plan.design_id)}/candidates/${encodeURIComponent(c.id)}/files`;
          if (nb.native_path) dlLinks.push(`<a class="text-link" href="${baseDl}/native" download>${nb.kind === 'assembly' ? 'SLDASM' : 'SLDPRT'}</a>`);
          if (nb.step_path) dlLinks.push(`<a class="text-link" href="${baseDl}/step" download>STEP</a>`);
          if (nb.views_sheet_path) dlLinks.push(`<a class="text-link" href="${baseDl}/views" target="_blank" rel="noopener">四视图</a>`);
          if (nb.slddrw_path) dlLinks.push(`<a class="text-link" href="${baseDl}/slddrw" download>GB工程图</a>`);
          if (nb.zip_path) dlLinks.push(`<a class="text-link" href="${baseDl}/zip" download>装配ZIP</a>`);
          if (c.external_fea_audit?.stress_views_path) dlLinks.push(`<a class="text-link" href="${baseDl}/fea_views" target="_blank" rel="noopener">应力云图</a>`);
          if (c.external_fea_audit?.receipt_path) dlLinks.push(`<a class="text-link" href="${baseDl}/fea_receipt" download>FEA回执</a>`);
          const motionStr = nb.kind === 'assembly'
            ? `<br><small>${nb.mate_count}配合 · ${nb.motion_pose_count}姿态 · ${nb.interference_count}干涉 · 误差${nb.motion_max_pos_err_mm ?? 0}mm</small>`
            : `<br><small>尺寸 ${(nb.dims_mm || []).join('×')} mm · ${nb.bodies}实体</small>`;
          nativeHtml = `
            <strong>${nb.measured_mass_kg ?? '-'} kg</strong>
            <small>(体积差 ${nb.volume_error_pct != null ? (nb.volume_error_pct >= 0 ? '+' : '') + nb.volume_error_pct + '%' : '-'})</small>
            ${motionStr}
            <div class="case-dl-links">${dlLinks.join(' · ')}</div>
          `;
          if (nb.views_sheet_path && gallery) {
            builtViewCount++;
            const fig = doc.createElement('figure');
            fig.className = 'case-view-card';
            const vurl = `${baseDl}/views?t=${Date.now()}`;
            fig.innerHTML = `
              <figcaption><strong>${esc(c.id)}</strong> · ${esc(formatOverridePairs(c.overrides))} · 实测 ${esc(nb.measured_mass_kg ?? '-')} kg · SF=${esc(a.safety_factor)}</figcaption>
              <img src="${vurl}" alt="${esc(c.id)} 四视图" loading="lazy">
            `;
            fig.querySelector('img')?.addEventListener('click', () => window.open(`${baseDl}/views`, '_blank'));
            gallery.append(fig);
          }
        }

        const tr = doc.createElement('tr');
        if (c.recommended) tr.classList.add('case-row-recommended');
        tr.innerHTML = `
          <td><strong>#${c.rank ?? '-'}</strong>${c.recommended ? '<br><span class="case-pill tone-ok">推荐</span>' : ''}${c.pareto_optimal ? '<br><span class="case-pill tone-pareto">Pareto ★</span>' : ''}</td>
          <td><code>${esc(c.id)}</code></td>
          <td><code>${esc(formatOverridePairs(c.overrides))}</code></td>
          <td><strong>${esc(a.estimated_mass_kg)} kg</strong><br><small>${esc(a.estimated_volume_mm3)} mm³</small></td>
          <td>${esc(a.max_stress_mpa)} MPa<br><strong>SF = ${esc(a.safety_factor)}</strong></td>
          <td>${extraLines.map(esc).join('<br>') || '-'}</td>
          <td>
            <span class="case-pill tone-${st.geometry.tone}">${esc(st.geometry.text)}</span><br>
            <span class="case-pill tone-${st.analytical.tone}">${esc(st.analytical.text)}</span><br>
            <span class="case-pill tone-${st.mechanical.tone}">${esc(st.mechanical.text)}</span>
          </td>
          <td>${nativeHtml}</td>
          <td class="case-actions-cell">
            <button type="button" class="button primary" data-build-cand="${esc(c.id)}"${state.busy ? ' disabled' : ''}>${nb ? '重新真机建模' : '真机建模验收'}</button>
            ${nb?.ok ? `<button type="button" class="button" data-run-fea="${esc(c.id)}"${state.busy ? ' disabled' : ''}>🔬 独立3D有限元</button>` : ''}
            <button type="button" class="button" data-run-dfm="${esc(c.id)}"${state.busy ? ' disabled' : ''}>🏭 DFM 体检</button>
            ${c.kind === 'part' ? `<button type="button" class="button" data-open-workshop="${esc(c.id)}">载入自由工坊</button>` : ''}
          </td>
        `;
        tr.querySelector(`[data-build-cand="${c.id}"]`)?.addEventListener('click', () => runBuildCandidate(plan.design_id, c.id));
        tr.querySelector(`[data-run-fea="${c.id}"]`)?.addEventListener('click', () => runIndependentFea(plan.design_id, c.id));
        tr.querySelector(`[data-run-dfm="${c.id}"]`)?.addEventListener('click', () => {
          if (typeof deps.runCandidateDfm === 'function') {
            deps.runCandidateDfm(plan.design_id, c.id);
          } else if (globalThis.caseDfmCtrl?.runCandidateDfm) {
            globalThis.caseDfmCtrl.runCandidateDfm(plan.design_id, c.id);
          }
        });
        tr.querySelector(`[data-open-workshop="${c.id}"]`)?.addEventListener('click', () => {
          if (c.instruction && typeof deps.loadIntoWorkshop === 'function') {
            deps.loadIntoWorkshop(c.instruction, `已载入等级 2 方案 ${plan.design_id} / ${c.id}（${formatOverridePairs(c.overrides)}）至自由零件工坊。`);
          }
        });
        candBody?.append(tr);
      }

      if ($('caseViewsGalleryWrap')) $('caseViewsGalleryWrap').hidden = builtViewCount === 0;

      // Rejected controls table
      const rejBody = $('caseRejectedBody');
      if (rejBody) {
        rejBody.replaceChildren();
        const rej = plan.rejected || [];
        if (!rej.length) {
          rejBody.innerHTML = '<tr><td colspan="4" class="note">本次扫参全部候选均满足约束（如需验证拒绝对照，可在扫参序列中加入超包络或过薄规格）。</td></tr>';
        } else {
          for (const r of rej) {
            const tr = doc.createElement('tr');
            tr.innerHTML = `
              <td><code>${esc(r.id)}</code></td>
              <td><code>${esc(formatOverridePairs(r.overrides))}</code></td>
              <td><code>${esc((r.failure_codes || []).join(', '))}</code></td>
              <td>${esc((r.failure_reasons || []).join('；'))}</td>
            `;
            rejBody.append(tr);
          }
        }
      }

      // Render external FEA panel status & redesign trajectory for selected candidate
      renderFeaAuditReadout();
      renderFeaRedesignTrajectory();
    }

    function renderFeaRedesignTrajectory() {
      const box = $('caseFeaRedesignBox');
      const btn = $('caseFeaRedesignBtn');
      const plan = state.currentPlan;
      if (btn) {
        btn.disabled = state.busy || !(plan?.candidates || []).length;
      }
      if (!box) return;
      const rh = plan?.fea_redesign_history;
      const rsum = summarizeFeaRedesign(rh);
      if (!rsum.available) {
        box.hidden = true;
        box.replaceChildren();
        return;
      }
      box.hidden = false;
      box.innerHTML = `
        <div class="case-summary-bar" style="${rsum.tone === 'ok' ? 'background:#f0fdf4;border-color:#86efac' : (rsum.tone === 'bad' ? 'background:#fef2f2;border-color:#fca5a5' : '')}">
          <span class="case-pill tone-${rsum.tone}">${esc(rsum.badge)}</span>
          <span><code>sw_solver_calls=0</code></span>
        </div>
        ${rh.engineering_advice ? `<p class="note" style="margin:6px 0 0;color:#b91c1c"><strong>工程建议：</strong>${esc(rh.engineering_advice)}</p>` : ''}
        <div class="case-table-wrap" style="margin-top:8px">
          <table class="case-table">
            <thead>
              <tr><th>轮次</th><th>候选</th><th>参数</th><th>实测质量(kg)</th><th>工程应力(MPa)</th><th>最大位移(mm)</th><th>安全系数</th><th>一阶模态(Hz)</th><th>状态</th><th>物理诊断与升规动作</th></tr>
            </thead>
            <tbody>
              ${rh.iterations.map(it => `
                <tr>
                  <td>R${esc(it.iteration)}</td>
                  <td><code>${esc(it.candidate_id)}</code></td>
                  <td><code>${esc(formatOverridePairs(it.overrides))}</code></td>
                  <td>${esc(it.measured_mass_kg ?? '-')}</td>
                  <td>${esc(it.fea_max_stress_mpa ?? '-')}</td>
                  <td>${esc(it.fea_max_displacement_mm ?? '-')}</td>
                  <td><strong>${esc(it.fea_safety_factor ?? '-')}</strong></td>
                  <td>${it.first_natural_freq_hz != null ? `${esc(it.first_natural_freq_hz)} Hz` : '-'}</td>
                  <td><span class="case-pill tone-${it.mechanical_status === 'passed' ? 'ok' : (it.mechanical_status === 'failed' ? 'bad' : 'warn')}">${esc(it.mechanical_status)}</span></td>
                  <td>${esc(it.action || '-')}</td>
                </tr>
              `).join('')}
            </tbody>
          </table>
        </div>
      `;
    }

    async function runFeaRedesignLoop() {
      if (state.busy || !state.currentPlan) return;
      const did = state.currentPlan.design_id;
      const startCid = $('caseFeaCandidateSelect')?.value || null;
      const maxIter = Number($('caseFeaRedesignMaxIter')?.value || 3);
      state.busy = true;
      setStatus(`正在启动 3D FEA 闭环自动优化（最多 ${maxIter} 轮：真机建模 → C3D10 静力+模态 → 超标按刚度/强度物理升规重算）…`);
      renderPlan(state.currentPlan);
      try {
        const resp = await apiJson(
          `/api/workbench/case-designs/${encodeURIComponent(did)}/fea-redesign-loop`,
          {
            method: 'POST',
            body: JSON.stringify({
              start_candidate_id: startCid,
              max_iterations: maxIter,
              draw_part: Boolean($('caseDrawPart')?.checked),
              draw_assembly: Boolean($('caseDrawAssembly')?.checked),
            }),
          }
        );
        renderPlan(resp.plan);
        const rh = resp.redesign || {};
        const focusCid = rh.accepted_candidate_id || rh.iterations?.[rh.iterations.length - 1]?.candidate_id || startCid;
        if (focusCid && $('caseFeaCandidateSelect')) {
          $('caseFeaCandidateSelect').value = focusCid;
          renderFeaAuditReadout();
        }
        setStatus(
          rh.converged_to_accepted
            ? `3D FEA 闭环自动优化成功！第 ${rh.iterations_executed} 轮放行候选 ${rh.accepted_candidate_id}（mechanical_status=passed, engineering_accepted=true）！`
            : `3D FEA 闭环自动优化结束（${rh.status}，执行 ${rh.iterations_executed} 轮）：${rh.engineering_advice || '请查看下方迭代轨迹。'}`,
          !rh.converged_to_accepted
        );
        await refreshDiskBudget();
        await refreshHistory();
      } catch (err) {
        setStatus(`3D FEA 闭环自动优化失败：${err.message}`, true);
      } finally {
        state.busy = false;
        if (state.currentPlan) renderPlan(state.currentPlan);
      }
    }

    function renderFeaAuditReadout() {
      const out = $('caseFeaAuditResult');
      const sel = $('caseFeaCandidateSelect');
      const runBtn = $('caseRunFeaBtn');
      const visBox = $('caseFeaVisualBox');
      if (!out || !sel || !state.currentPlan) return;
      const cand = (state.currentPlan.candidates || []).find(c => c.id === sel.value);
      if (runBtn) {
        runBtn.disabled = state.busy || !cand?.native_build?.ok;
        runBtn.title = cand?.native_build?.ok
          ? '调用独立 Gmsh+SciPy C3D10 二次四面体 3D 求解器执行 3 级网格收敛校核（无需 SolidWorks Simulation）'
          : '请先对该候选执行 SolidWorks 真机建模验收';
      }
      const aud = cand?.external_fea_audit;
      if (!aud) {
        out.textContent = cand?.native_build?.ok
          ? `候选 ${cand.id} 已真机建出（native_sha256=${String(cand.native_build.native_sha256 || '').slice(0, 12)}…），可点击「🔬 运行独立 3D 有限元 (Gmsh+C3D10)」完成 M3/M4 闭环校核。`
          : '请先对候选执行「真机建模验收」，再运行独立 3D 有限元校核或绑定外部 FEA 回执。';
        if (visBox) {
          visBox.hidden = true;
          visBox.replaceChildren();
        }
        return;
      }
      const sum = summarizeFeaAudit(aud);
      out.textContent = `核验结论：mechanical_status=${aud.mechanical_status} · engineering_accepted=${aud.engineering_accepted}` +
        (aud.issues?.length ? ` · 拦截项：${aud.issues.join(', ')}` : ' · 版本、材料、载荷与 3 级网格收敛全部核验通过！');
      if (!visBox) return;
      const did = state.currentPlan.design_id;
      const cid = cand.id;
      const baseDl = `/api/workbench/case-designs/${encodeURIComponent(did)}/candidates/${encodeURIComponent(cid)}/files`;
      const levels = Array.isArray(aud.mesh_levels) ? aud.mesh_levels : [];
      const lvlTable = levels.length ? `
        <div class="case-table-wrap" style="margin-top:8px">
          <table class="case-table">
            <thead>
              <tr><th>网格层级</th><th>网格尺寸(mm)</th><th>C3D10 单元</th><th>自由度 DOFs</th><th>最大位移(mm)</th><th>工程 Von Mises(MPa)</th><th>位移变化%</th><th>应力变化%</th><th>力平衡残差</th><th>耗时(s)</th></tr>
            </thead>
            <tbody>
              ${levels.map(lv => `
                <tr>
                  <td>L${esc(lv.level)} (${esc(lv.label || '')})</td>
                  <td>${esc(lv.h_max_mm)}</td>
                  <td>${esc(lv.elements)}</td>
                  <td>${esc(lv.dofs)}</td>
                  <td>${esc(lv.max_displacement_mm)}</td>
                  <td><strong>${esc(lv.engineering_vm_mpa)}</strong></td>
                  <td>${lv.disp_change_pct != null ? `${esc(lv.disp_change_pct)}%` : '-'}</td>
                  <td>${lv.stress_change_pct != null ? `${esc(lv.stress_change_pct)}%` : '-'}</td>
                  <td><code>${esc(lv.equilibrium_rel_err)}</code></td>
                  <td>${esc(lv.solve_s)}</td>
                </tr>
              `).join('')}
            </tbody>
          </table>
        </div>
      ` : '';
      const imgHtml = aud.stress_views_path
        ? `<figure class="case-view-card" style="margin-top:10px;max-width:760px"><figcaption>独立 3D C3D10 Von Mises 应力云图（${esc(cid)} · ${esc(aud.fea_max_stress_mpa ?? '-')} MPa · SF=${esc(aud.fea_safety_factor ?? '-')}${aud.first_natural_freq_hz != null ? ` · f₁=${esc(aud.first_natural_freq_hz)} Hz` : ''}）</figcaption><img src="${baseDl}/fea_views?t=${Date.now()}" alt="3D Von Mises 应力云图" onclick="window.open('${baseDl}/fea_views','_blank')"></figure>`
        : '';
      const msum = summarizeModalAnalysis(aud.modal_analysis);
      visBox.hidden = false;
      visBox.innerHTML = `
        <div class="case-summary-bar" style="${sum.tone === 'ok' ? 'background:#f0fdf4;border-color:#86efac' : (sum.tone === 'bad' ? 'background:#fef2f2;border-color:#fca5a5' : '')}">
          <span class="case-pill tone-${sum.tone}">${esc(sum.statusText)}</span>
          <span>工程 Von Mises：<strong>${esc(aud.fea_max_stress_mpa ?? '-')} MPa</strong></span>
          <span>安全系数：<strong>${esc(aud.fea_safety_factor ?? '-')}</strong></span>
          ${aud.fea_max_displacement_mm != null ? `<span>最大位移：<strong>${esc(aud.fea_max_displacement_mm)} mm</strong></span>` : ''}
          ${msum.available ? `<span class="case-pill tone-${msum.tone}">3D 模态：${esc(msum.text)}</span>` : ''}
          <span>网格收敛：${esc(sum.convergenceText)}</span>
          <span><code>sw_solver_calls=${esc(aud.sw_solver_calls ?? 0)}</code></span>
        </div>
        ${aud.joint_model ? `<p class="note" style="margin:6px 0 0"><strong>装配界面模型：</strong><code>${esc(aud.joint_model)}</code></p>` : ''}
        ${aud.bc_summary ? `<p class="note" style="margin:4px 0 0"><strong>边界与载荷：</strong>${esc(aud.bc_summary)}</p>` : ''}
        <div class="row" style="margin-top:8px;gap:10px;flex-wrap:wrap">
          ${aud.receipt_path ? `<a class="button" href="${baseDl}/fea_receipt" download>下载完整 3D FEA 回执 (.json)</a>` : ''}
          ${aud.stress_views_path ? `<a class="button" href="${baseDl}/fea_views" target="_blank" rel="noopener">新标签查看应力云图 (.png)</a>` : ''}
          ${aud.evidence_id ? `<span class="note">回执 ID：<code>${esc(aud.evidence_id)}</code> · 引擎：<code>${esc(aud.backend || '-')}</code></span>` : ''}
        </div>
        ${lvlTable}
        ${imgHtml}
      `;
    }

    async function refreshDiskBudget() {
      const el = $('caseDiskBudgetHint');
      if (!el) return;
      try {
        const db = await apiJson('/api/workbench/disk-budget');
        el.textContent = `磁盘预算：剩余 ${db.drive_free_gb ?? db.disk_free_gb ?? '-'} GB（安全下限 ${db.min_free_disk_gb ?? 2.0} GB · 历史 FEA 产物仅 ${db.fea_artifact_mb ?? 0} MB · 全内存零网格草稿）`;
      } catch (_err) {
        // Silent optional telemetry
      }
    }

    async function runIndependentFea(designId, candidateId) {
      if (state.busy || !designId || !candidateId) return;
      state.busy = true;
      setStatus(`正在对候选 ${candidateId} 运行独立 3D 二次四面体有限元（Gmsh+SciPy C3D10 · 3 级网格加密收敛校核 · 全内存零草稿盘）…`);
      if (state.currentPlan) renderPlan(state.currentPlan);
      try {
        const resp = await apiJson(
          `/api/workbench/case-designs/${encodeURIComponent(designId)}/candidates/${encodeURIComponent(candidateId)}/run-fea`,
          {method: 'POST', body: JSON.stringify({})}
        );
        renderPlan(resp.plan);
        const sel = $('caseFeaCandidateSelect');
        if (sel) sel.value = candidateId;
        renderFeaAuditReadout();
        const aud = resp.audit || {};
        const kb = resp.receipt?.disk_total_kb ?? aud.disk_total_kb ?? '-';
        setStatus(
          `独立 3D FEA 校核完成（${candidateId}）：mechanical_status=${aud.mechanical_status} · 工程 Von Mises=${aud.fea_max_stress_mpa} MPa · SF=${aud.fea_safety_factor} · 位移=${aud.fea_max_displacement_mm} mm · 收敛=${aud.mesh_converged}（Δu=${aud.disp_change_pct}% / Δσ=${aud.stress_change_pct}%）· 仅占盘 ${kb} KB！`,
          aud.mechanical_status === 'failed' || aud.mechanical_status === 'stale'
        );
        await refreshDiskBudget();
        await refreshHistory();
      } catch (err) {
        setStatus(`独立 3D FEA 运行失败：${err.message}`, true);
      } finally {
        state.busy = false;
        if (state.currentPlan) {
          renderPlan(state.currentPlan);
          const sel = $('caseFeaCandidateSelect');
          if (sel) sel.value = candidateId;
          renderFeaAuditReadout();
        }
      }
    }

    async function runPlan() {
      if (state.busy) return;
      let req;
      try {
        req = collectFormRequest();
      } catch (err) {
        setStatus(err.message, true);
        return;
      }
      state.busy = true;
      setStatus('正在执行案例适用性审查、解析初算与国标/L1 多候选预检…');
      try {
        const plan = await apiJson('/api/workbench/case-designs/plan', {
          method: 'POST',
          body: JSON.stringify(req),
        });
        renderPlan(plan);
        setStatus(`已完成 ${plan.summary?.total_evaluated || 0} 个候选评估：可行 ${plan.summary?.feasible_count || 0} 个，拒绝对照 ${plan.summary?.rejected_count || 0} 个。`);
        await refreshHistory();
      } catch (err) {
        setStatus(`规划失败：${err.message}`, true);
      } finally {
        state.busy = false;
      }
    }

    async function runBuildCandidate(designId, candidateId) {
      if (state.busy) return;
      if (deps.isNativeBlocked?.()) {
        setStatus('SolidWorks 未绑定或存在待复核守卫，请先点击顶部「一键启动 / 绑定 SolidWorks」。', true);
        return;
      }
      state.busy = true;
      setStatus(`正在 SolidWorks 真机建出并实测候选 ${candidateId}（含四视图渲染${$('caseDrawAssembly')?.checked ? ' + GB A3 工程图' : ''}）…`);
      if (state.currentPlan) renderPlan(state.currentPlan);
      try {
        const drawPart = Boolean($('caseDrawPart')?.checked);
        const drawAsm = Boolean($('caseDrawAssembly')?.checked);
        const resp = await apiJson(
          `/api/workbench/case-designs/${encodeURIComponent(designId)}/candidates/${encodeURIComponent(candidateId)}/build`,
          {method: 'POST', body: JSON.stringify({draw_part: drawPart, draw_assembly: drawAsm})}
        );
        renderPlan(resp.plan);
        const nb = resp.native_build || {};
        setStatus(
          nb.ok
            ? `候选 ${candidateId} 真机验收通过！实测质量 ${nb.measured_mass_kg ?? '-'} kg（体积误差 ${nb.volume_error_pct ?? 0}%），耗时 ${nb.elapsed_s ?? '-'} s。`
            : `候选 ${candidateId} 真机建模未完全通过，请查看详情警告。`,
          !nb.ok
        );
        await refreshHistory();
      } catch (err) {
        setStatus(`真机建模失败：${err.message}`, true);
      } finally {
        state.busy = false;
        if (state.currentPlan) renderPlan(state.currentPlan);
      }
    }

    async function runBatchBuildTopK() {
      if (state.busy || !state.currentPlan) return;
      if (deps.isNativeBlocked?.()) {
        setStatus('SolidWorks 未绑定或存在待复核守卫，请先点击顶部「一键启动 / 绑定 SolidWorks」。', true);
        return;
      }
      const designId = state.currentPlan.design_id;
      state.busy = true;
      setStatus('正在顺序执行 Top-2 候选的 SolidWorks 真机并排建模与实测对照…');
      renderPlan(state.currentPlan);
      try {
        const drawPart = Boolean($('caseDrawPart')?.checked);
        const drawAsm = Boolean($('caseDrawAssembly')?.checked);
        const resp = await apiJson(
          `/api/workbench/case-designs/${encodeURIComponent(designId)}/build-batch`,
          {method: 'POST', body: JSON.stringify({top_k: 2, draw_part: drawPart, draw_assembly: drawAsm})}
        );
        renderPlan(resp.plan);
        const okCnt = (resp.built || []).filter(r => r.ok).length;
        const failCnt = (resp.failed || []).length;
        setStatus(`批量对比建模完成：通过 ${okCnt}/${(resp.requested || []).length} 个候选${failCnt ? `，失败 ${failCnt} 个` : ''}，可点击「打包整套对比交付 ZIP」一键下载！`, failCnt > 0);
        await refreshHistory();
      } catch (err) {
        setStatus(`批量真机建模失败：${err.message}`, true);
      } finally {
        state.busy = false;
        if (state.currentPlan) renderPlan(state.currentPlan);
      }
    }

    async function runAuditFea() {
      if (!state.currentPlan) return;
      const cid = $('caseFeaCandidateSelect')?.value;
      if (!cid) return;
      let payload;
      try {
        payload = JSON.parse($('caseFeaJsonInput')?.value || '{}');
      } catch (err) {
        setStatus(`外部 FEA JSON 解析失败：${err.message}`, true);
        return;
      }
      try {
        const resp = await apiJson(
          `/api/workbench/case-designs/${encodeURIComponent(state.currentPlan.design_id)}/candidates/${encodeURIComponent(cid)}/audit-fea`,
          {method: 'POST', body: JSON.stringify({evidence: payload})}
        );
        renderPlan(resp.plan);
        setStatus(`已完成候选 ${cid} 外部 FEA 核验：mechanical_status=${resp.audit?.mechanical_status}。`);
      } catch (err) {
        setStatus(`外部 FEA 核验失败：${err.message}`, true);
      }
    }

    function fillFeaSample(staleMode) {
      if (!state.currentPlan) return;
      const cid = $('caseFeaCandidateSelect')?.value;
      const cand = (state.currentPlan.candidates || []).find(c => c.id === cid);
      const nb = cand?.native_build || {};
      const sample = {
        id: staleMode ? 'ext_fea_stale_old_rev' : `ext_fea_${cid}_verified`,
        backend: 'solidworks_simulation_external',
        scope: 'engineering',
        native_sha256: staleMode ? '0'.repeat(64) : (nb.native_sha256 || 'build_candidate_first'),
        material_id: state.currentPlan.material?.id || '45_QT',
        load_signature: state.currentPlan.load_signature || '',
        solver_error: 0,
        mesh_converged: true,
        max_stress_mpa: Number(((cand?.analysis?.max_stress_mpa || 40) * 1.05).toFixed(2)),
        safety_factor: Number(((cand?.analysis?.safety_factor || 2.5) * 0.95).toFixed(3)),
      };
      if ($('caseFeaJsonInput')) $('caseFeaJsonInput').value = JSON.stringify(sample, null, 2);
    }

    function renderLibraryInventory() {
      const host = $('caseLibraryInventory');
      if (!host || !state.library) return;
      const archived = state.library.archived_cases || [];
      const custom = state.library.custom_cases || [];
      const rows = [];
      for (const c of custom) {
        rows.push(`<li><strong>[自定义沉淀] ${esc(c.title)}</strong>（<code>${esc(c.id)}</code>）· ${esc(c.function_label)} · <code>${esc(c.geometry_status)}</code> · SHA ${esc((c.native_sha256 || c.instruction_sha256 || '').slice(0, 12))}</li>`);
      }
      for (const a of archived) {
        rows.push(`<li><strong>[历史M4归档] ${esc(a.id)}</strong>（${esc(a.family)}）· SHA校验：${a.integrity_verified ? '✅ 完整' : '⚠️ 未命中'} · <code>mechanical_status=${esc(a.mechanical_status)}</code></li>`);
      }
      host.innerHTML = rows.length ? `<ul>${rows.join('')}</ul>` : '<p class="note">暂无自定义或归档扩展案例；在自由零件工坊建完零件后可点击「★ 沉淀为等级 2 案例」入库。</p>';
    }

    async function refreshHistory() {
      const list = $('caseHistoryList');
      if (!list) return;
      try {
        const data = await apiJson('/api/workbench/case-designs');
        const rows = data.designs || [];
        list.replaceChildren();
        if (!rows.length) {
          list.innerHTML = '<li class="note">暂无已保存的等级 2 案例设计记录。</li>';
          return;
        }
        for (const r of rows) {
          const li = doc.createElement('li');
          const btn = doc.createElement('button');
          btn.type = 'button';
          btn.className = 'text-link';
          btn.textContent = `${r.task_name} (${r.design_id}) · 可行 ${r.summary?.feasible_count ?? 0} / 已建 ${r.summary?.native_passed_count ?? 0}`;
          btn.addEventListener('click', async () => {
            try {
              const full = await apiJson(`/api/workbench/case-designs/${encodeURIComponent(r.design_id)}`);
              renderPlan(full);
              setStatus(`已载入历史设计方案 ${r.design_id}。`);
            } catch (err) {
              setStatus(`读取失败：${err.message}`, true);
            }
          });
          li.append(btn);
          list.append(li);
        }
      } catch (err) {
        list.innerHTML = `<li class="note">读取历史设计失败：${esc(err.message)}</li>`;
      }
    }

    async function registerFromWorkshop(payload) {
      const rec = await apiJson('/api/workbench/case-library/register', {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      await loadLibrary(true);
      return rec;
    }

    async function loadLibrary(force = false) {
      if (state.library && !force) return state.library;
      state.library = await apiJson('/api/workbench/case-library');
      const matSel = $('caseMaterialSelect');
      if (matSel) {
        matSel.replaceChildren();
        for (const m of (state.library.materials || [])) {
          const opt = doc.createElement('option');
          opt.value = m.id;
          opt.textContent = `${m.name}（σs=${m.yield_mpa} MPa, ρ=${m.density_kg_m3}）`;
          matSel.append(opt);
        }
      }
      if (!state.activeCaseId && state.library.builtin_cases?.length) {
        selectCase(state.library.builtin_cases[0].id);
      } else {
        renderCaseCards();
      }
      renderLibraryInventory();
      await refreshHistory();
      return state.library;
    }

    $('caseMaterialSelect')?.addEventListener('change', renderMaterialHint);
    $('caseRunPlanBtn')?.addEventListener('click', runPlan);
    $('caseBatchBuildBtn')?.addEventListener('click', runBatchBuildTopK);
    $('caseFeaCandidateSelect')?.addEventListener('change', renderFeaAuditReadout);
    $('caseRunFeaBtn')?.addEventListener('click', () => {
      const cid = $('caseFeaCandidateSelect')?.value;
      if (state.currentPlan?.design_id && cid) {
        runIndependentFea(state.currentPlan.design_id, cid);
      }
    });
    $('caseFeaRedesignBtn')?.addEventListener('click', runFeaRedesignLoop);
    $('caseFeaAuditBtn')?.addEventListener('click', runAuditFea);
    $('caseFeaSampleMatch')?.addEventListener('click', () => fillFeaSample(false));
    $('caseFeaSampleStale')?.addEventListener('click', () => fillFeaSample(true));
    $('caseHistoryRefresh')?.addEventListener('click', () => refreshHistory());

    return {
      open: async () => {
        try {
          const lib = await loadLibrary(false);
          refreshDiskBudget();
          const nBuilt = (lib.builtin_cases || []).length;
          const nCust = (lib.custom_parametric_cases || []).length;
          setStatus(`已载入 ${nBuilt} 类内置工程案例${nCust ? ` + ${nCust} 类自定义可参变案例` : ''}与国标材料库。请设定功能、载荷与扫参范围后运行多候选比选。`);
        } catch (err) {
          setStatus(`加载案例库失败：${err.message}`, true);
        }
      },
      openDesign: async (designId) => {
        await loadLibrary(false);
        refreshDiskBudget();
        const full = await apiJson(`/api/workbench/case-designs/${encodeURIComponent(designId)}`);
        renderPlan(full);
        setStatus(`已从语言设计 L1 载入关联方案 ${designId}（可对比全部候选、运行独立 3D FEA 或审验外部回执）。`);
      },
      selectCase,
      registerFromWorkshop,
      getState: () => state,
    };
  }

  return {
    parseNumberList,
    formatOverridePairs,
    summarizeCandidateStatus,
    summarizeFeaAudit,
    summarizeModalAnalysis,
    summarizeFeaRedesign,
    buildPlanRequestFromValues,
    mount,
  };
}));
