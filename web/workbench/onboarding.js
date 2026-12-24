/* First-Run 3-Step Onboarding Wizard & Built-In Open-Source Demo Launcher (v4.0-M3)
 * Zero-CDN, zero-SolidWorks-required first-run experience with instant 3D + DFM + GB A3 PDF showcase.
 * UMD-compatible for both browser workbench and Node UI verification tests.
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.workbenchOnboarding = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  function esc(s) {
    return String(s ?? '').replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }

  const MODE_OPTIONS = [
    {
      id: 'opensource_local',
      title: '纯开源本地模式（推荐 · 零配置即用）',
      desc: '内置 OpenCASCADE 3D 建模 + WebGL 3D 视窗 + 零 COM DFM 体检 + GB A3 生产工程图 PDF + 6 件套工厂打包，无需 SolidWorks 与 AI 密钥。',
    },
    {
      id: 'ai_assisted',
      title: 'AI 辅助读图与自然语言建模',
      desc: '在纯开源本地内核基础上，接入 DeepSeek / 通义千问 / OpenAI 密钥，实现工程图视觉识别、自然语言生成与自动修模闭环。',
    },
    {
      id: 'solidworks_native',
      title: 'SolidWorks 2020–2025 原生特征树联机',
      desc: '本机已安装 SolidWorks 时可直出可编辑原生 .SLDPRT / .SLDASM / .SLDDRW 与钣金折弯特征树。',
    },
  ];

  function renderReadinessHtml(state) {
    const rd = (state && state.readiness) || {};
    const occBadge = rd.opencascade_ready
      ? '<span class="case-pill tone-ok">OpenCASCADE 3D 内核就绪</span>'
      : '<span class="case-pill tone-warn">OpenCASCADE 待安装 (gmsh)</span>';
    const modeLabel = rd.storage_mode === 'user_appdata'
      ? '系统用户目录 (%LOCALAPPDATA%)'
      : rd.storage_mode === 'env_override'
        ? '自定义数据目录'
        : '便携工作区目录';
    const freeTxt = rd.disk_free_gb !== null && rd.disk_free_gb !== undefined
      ? `${rd.disk_free_gb} GB 可用`
      : '未知';
    return `
      <div class="dfm-summary-bar" style="margin:8px 0">
        ${occBadge}
        <div>
          <strong>零 SolidWorks 即可启动 3D 建模、DFM 与工程图</strong>
          <div class="note">
            存储模式：${esc(modeLabel)} · 磁盘余量：<strong>${esc(freeTxt)}</strong> · 内置开源示例：<strong>${esc(rd.demo_count ?? 3)}</strong> 个
          </div>
          <div class="note">数据目录：<code>${esc(rd.data_root || '-')}</code></div>
        </div>
      </div>
    `;
  }

  function renderModeChoicesHtml(selectedMode) {
    const cur = selectedMode || 'opensource_local';
    return MODE_OPTIONS.map((m) => `
      <label class="asm-card" style="display:block;margin:8px 0;padding:10px 12px;cursor:pointer;border:${cur === m.id ? '2px solid #0f6a52' : '1px solid var(--border)'}">
        <div style="display:flex;align-items:center;gap:8px">
          <input type="radio" name="onboardingMode" value="${esc(m.id)}"${cur === m.id ? ' checked' : ''}>
          <strong>${esc(m.title)}</strong>
        </div>
        <div class="note" style="margin:4px 0 0 22px">${esc(m.desc)}</div>
      </label>
    `).join('');
  }

  function renderDemoCardsHtml(demos, opts = {}) {
    const list = Array.isArray(demos) ? demos : [];
    const compact = Boolean(opts.compact);
    if (!list.length) {
      return '<p class="note">暂无内置示例项目。</p>';
    }
    return `
      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(${compact ? '220px' : '250px'},1fr));gap:10px;margin-top:8px">
        ${list.map((d) => {
          const highlights = Array.isArray(d.highlights) ? d.highlights : [];
          return `
            <div class="asm-card" style="padding:12px;display:flex;flex-direction:column;justify-content:space-between;gap:8px">
              <div>
                <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap">
                  <span class="case-pill tone-ok">${esc(d.category)}</span>
                  <small class="note">${esc(d.material)}</small>
                </div>
                <strong style="display:block;margin:6px 0 4px">${esc(d.title)}</strong>
                <p class="note" style="margin:0 0 6px">${esc(d.summary)}</p>
                ${!compact && highlights.length ? `
                  <ul style="margin:4px 0 0;padding-left:16px;font-size:12px;color:#334155">
                    ${highlights.map((h) => `<li>${esc(h)}</li>`).join('')}
                  </ul>
                ` : ''}
              </div>
              <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:4px">
                <button type="button" class="button primary" data-launch-demo="${esc(d.demo_id)}" style="flex:1">⚡ 一键建 3D + 图纸</button>
              </div>
            </div>
          `;
        }).join('')}
      </div>
    `;
  }

  function renderDemoLaunchReceiptHtml(res) {
    if (!res || typeof res !== 'object') return '';
    const demo = res.demo || {};
    const occ = res.occ_build || {};
    const mp = occ.manufacturing?.mass_properties || {};
    const dfm = res.dfm || null;
    const drw = res.drawing || null;
    const urls = occ.urls || {};
    const links = [];
    if (urls.step) links.push(`<a class="button" href="${esc(urls.step)}" style="text-decoration:none;font-size:12px">⬇ STEP 三维实体</a>`);
    if (urls.flat_dxf) links.push(`<a class="button" href="${esc(urls.flat_dxf)}" style="text-decoration:none;font-size:12px">⬇ 1:1 激光 DXF</a>`);
    if (drw && drw.download_url) links.push(`<a class="button primary" href="${esc(drw.download_url)}" style="text-decoration:none;font-size:12px">📐 下载 GB A3 工程图 PDF</a>`);

    const dfmTxt = dfm
      ? `DFM 评分 <strong>${esc(dfm.score)} / 100 · ${esc(dfm.grade_label || dfm.grade || dfm.status || '待复核')}</strong>`
      : '未运行 DFM';
    return `
      <div class="dfm-summary-bar" style="margin-top:8px">
        <span class="dfm-score-badge tone-ok">演示就绪 · 零 COM</span>
        <div>
          <strong>${esc(demo.title || occ.name)}</strong>
          <div class="note">
            质量：<strong>${esc(mp.mass_kg ?? '-')} kg</strong> ·
            体积：${esc(mp.volume_mm3 ?? '-')} mm³ ·
            ${dfmTxt} ·
            已自动归档至项目库
          </div>
        </div>
      </div>
      <div class="row" style="gap:8px;margin-top:6px;flex-wrap:wrap">${links.join(' ')}</div>
    `;
  }

  function mountOnboarding(deps = {}) {
    const doc = deps.document || (typeof document !== 'undefined' ? document : null);
    const fetchFn = deps.fetch || (typeof fetch === 'function' ? fetch.bind(globalThis) : null);
    const onDemoLaunched = deps.onDemoLaunched || null;
    const onOpenAISettings = deps.onOpenAISettings || null;
    if (!doc || !fetchFn) return null;
    const $ = (id) => doc.getElementById(id);

    let currentStep = 0;
    let state = null;
    let demos = [];
    let selectedMode = 'opensource_local';
    let launching = false;

    function showStep(stepIdx) {
      currentStep = Math.max(0, Math.min(2, Number(stepIdx || 0)));
      for (let i = 0; i < 3; i += 1) {
        const panel = $(`onboardingStep${i}`);
        if (panel) panel.hidden = i !== currentStep;
        const marker = $(`onboardingProgress${i}`);
        if (marker) {
          marker.dataset.state = i < currentStep ? 'done' : 'pending';
          if (i === currentStep) marker.setAttribute('aria-current', 'step');
          else marker.removeAttribute('aria-current');
        }
      }
      const prevBtn = $('onboardingPrevBtn');
      const nextBtn = $('onboardingNextBtn');
      const finishBtn = $('onboardingFinishBtn');
      if (prevBtn) prevBtn.hidden = currentStep === 0;
      if (nextBtn) nextBtn.hidden = currentStep === 2;
      if (finishBtn) finishBtn.hidden = currentStep !== 2;
      const stepLabel = $('onboardingStepIndicator');
      if (stepLabel) {
        const names = ['1 / 3 · 本地环境自检', '2 / 3 · 选择使用模式', '3 / 3 · 一键运行开源示例'];
        stepLabel.textContent = names[currentStep];
      }
    }

    function openWizard(startStep = 0) {
      const dlg = $('onboardingWizardDialog');
      showStep(startStep);
      if (dlg) {
        if (typeof dlg.showModal === 'function' && !dlg.open) dlg.showModal();
        else dlg.hidden = false;
      }
    }

    function closeWizard() {
      const dlg = $('onboardingWizardDialog');
      if (!dlg) return;
      if (typeof dlg.close === 'function' && dlg.open) dlg.close();
      else dlg.hidden = true;
    }

    function bindLaunchButtons(container) {
      if (!container) return;
      for (const btn of container.querySelectorAll('[data-launch-demo]')) {
        btn.addEventListener('click', () => launchDemo(btn.getAttribute('data-launch-demo')));
      }
    }

    async function loadStateAndDemos() {
      try {
        const [stResp, dmResp] = await Promise.all([
          fetchFn('/api/workbench/onboarding/state'),
          fetchFn('/api/workbench/demos'),
        ]);
        if (stResp.ok) {
          state = await stResp.json();
          selectedMode = state.preferred_mode || 'opensource_local';
        }
        if (dmResp.ok) {
          const dmData = await dmResp.json();
          demos = Array.isArray(dmData.demos) ? dmData.demos : [];
        }

        const rdBox = $('onboardingReadinessBox');
        if (rdBox) rdBox.innerHTML = renderReadinessHtml(state);

        const modeBox = $('onboardingModesBox');
        if (modeBox) {
          modeBox.innerHTML = renderModeChoicesHtml(selectedMode);
          for (const radio of modeBox.querySelectorAll('input[name="onboardingMode"]')) {
            radio.addEventListener('change', () => {
              selectedMode = radio.value;
            });
          }
        }

        const wizDemos = $('onboardingDemoGrid');
        if (wizDemos) {
          wizDemos.innerHTML = renderDemoCardsHtml(demos, { compact: true });
          bindLaunchButtons(wizDemos);
        }

        const homeDemos = $('homeDemoProjectsGrid');
        if (homeDemos) {
          homeDemos.innerHTML = renderDemoCardsHtml(demos, { compact: false });
          bindLaunchButtons(homeDemos);
        }

        if (state && state.should_show_wizard && deps.autoShowWizard !== false) {
          openWizard(0);
        }
        return { state, demos };
      } catch {
        return { state, demos };
      }
    }

    async function saveState(payload) {
      try {
        const resp = await fetchFn('/api/workbench/onboarding/state', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
        if (resp.ok) {
          state = await resp.json();
        }
        return state;
      } catch {
        return state;
      }
    }

    async function launchDemo(demoId) {
      if (launching) return null;
      launching = true;
      const buttons = doc.querySelectorAll?.('[data-launch-demo], #onboardingLaunchValveBtn') || [];
      for (const btn of buttons) btn.disabled = true;
      const homeStatus = $('homeDemoStatus');
      const wizStatus = $('onboardingStatus');
      const receiptBox = $('homeDemoReceiptBox');
      if (receiptBox) receiptBox.hidden = true;
      const msg = `正在用纯开源 OpenCASCADE 内核构建示例 ${demoId}（生成 3D STEP + DFM + GB A3 PDF）…`;
      if (homeStatus) homeStatus.textContent = msg;
      if (wizStatus) wizStatus.textContent = msg;
      try {
        const resp = await fetchFn(`/api/workbench/demos/${encodeURIComponent(demoId)}/launch`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ generate_drawing: true, run_dfm: true }),
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);

        await saveState({ completed: true, preferred_mode: selectedMode, last_demo_id: demoId });
        closeWizard();

        if (receiptBox) {
          receiptBox.hidden = false;
          receiptBox.innerHTML = renderDemoLaunchReceiptHtml(data);
        }
        const completed = ['3D 建模'];
        if (data.dfm) completed.push('DFM 体检');
        if (data.drawing?.download_url) completed.push('GB A3 工程图');
        const okMsg = `示例「${data.demo?.title || demoId}」已完成${completed.join('、')}。`;
        if (homeStatus) homeStatus.textContent = okMsg;
        if (wizStatus) wizStatus.textContent = okMsg;

        if (typeof onDemoLaunched === 'function') {
          try {
            await onDemoLaunched(data);
          } catch (err) {
            if (homeStatus) homeStatus.textContent = okMsg + `界面刷新失败，文件可在项目库查看。${err.message || err}`;
          }
        }
        return data;
      } catch (err) {
        const errMsg = `示例构建失败：${err.message || err}`;
        if (homeStatus) homeStatus.textContent = errMsg;
        if (wizStatus) wizStatus.textContent = errMsg;
        return null;
      } finally {
        launching = false;
        for (const btn of buttons) btn.disabled = false;
      }
    }

    $('openOnboardingBtn')?.addEventListener('click', () => openWizard(0));
    $('onboardingPrevBtn')?.addEventListener('click', () => showStep(currentStep - 1));
    $('onboardingNextBtn')?.addEventListener('click', async () => {
      if (currentStep === 1) {
        await saveState({ preferred_mode: selectedMode });
      }
      showStep(currentStep + 1);
    });
    $('onboardingSkipBtn')?.addEventListener('click', async () => {
      await saveState({ dismissed: true, preferred_mode: selectedMode });
      closeWizard();
    });
    $('onboardingFinishBtn')?.addEventListener('click', async () => {
      await saveState({ completed: true, preferred_mode: selectedMode });
      closeWizard();
    });
    const launchValveBtn = $('onboardingLaunchValveBtn');
    launchValveBtn?.addEventListener('click', async () => {
      const loadValveBtn = $('occLoadValveAsmBtn');
      if (!loadValveBtn || launchValveBtn.disabled) return;
      launchValveBtn.disabled = true;
      try {
        await saveState({ completed: true, preferred_mode: selectedMode });
        closeWizard();
        deps.onOpenValveViewer?.();
        loadValveBtn.click();
      } finally {
        launchValveBtn.disabled = false;
      }
    });
    $('onboardingOpenAIBtn')?.addEventListener('click', () => {
      closeWizard();
      if (typeof onOpenAISettings === 'function') onOpenAISettings();
    });

    if (deps.autoLoad !== false) {
      loadStateAndDemos();
    }

    return {
      loadStateAndDemos,
      openWizard,
      closeWizard,
      showStep,
      saveState,
      launchDemo,
      getStep: () => currentStep,
      getSelectedMode: () => selectedMode,
      getDemos: () => demos.slice(),
    };
  }

  return {
    MODE_OPTIONS,
    renderReadinessHtml,
    renderModeChoicesHtml,
    renderDemoCardsHtml,
    renderDemoLaunchReceiptHtml,
    mountOnboarding,
  };
});
