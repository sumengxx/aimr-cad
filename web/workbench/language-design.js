(function (root, factory) {
  const api = factory();
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (root) root.workbenchLanguageDesign = api;
}(typeof globalThis !== 'undefined' ? globalThis : this, () => {
  'use strict';

  const HDR = {'X-AIMR-AI-Settings': '1'};

  function summarizeSessionStatus(session) {
    const st = String(session?.status || 'idle');
    const mech = String(session?.mechanical_status || 'not_run');
    const accepted = Boolean(session?.engineering_accepted);
    const verifiedText = (mech === 'passed' && accepted)
      ? '真机建模 + 3D FEA 全部工程验收通过'
      : (mech === 'failed'
        ? '真机已验收 · 3D FEA 强度/刚度未通过'
        : '真机建模已验收（待 3D FEA 校核）');
    const map = {
      idle: {text: '待输入需求', tone: 'neutral', stepIndex: 0, canClarify: false, canOptimize: false, canBuild: false},
      needs_clarification: {text: '待澄清关键工况', tone: 'warn', stepIndex: 1, canClarify: true, canOptimize: false, canBuild: false},
      ready_to_optimize: {text: '关键参数已齐，可补充或优化', tone: 'pareto', stepIndex: 1, canClarify: true, canOptimize: true, canBuild: false},
      optimized: {text: '已完成多轮优化 · 待真机验收', tone: 'pareto', stepIndex: 2, canClarify: false, canOptimize: true, canBuild: true},
      verified_native: {text: verifiedText, tone: mech === 'failed' ? 'bad' : 'ok', stepIndex: 3, canClarify: false, canOptimize: true, canBuild: true},
      infeasible: {text: '物理约束无解（已拒绝静默放宽）', tone: 'bad', stepIndex: 2, canClarify: true, canOptimize: true, canBuild: false},
    };
    return map[st] || {text: st, tone: 'neutral', stepIndex: 0, canClarify: false, canOptimize: false, canBuild: false};
  }

  function summarizeFeaVerification(fv, mechStatus) {
    const st = String(fv?.mechanical_status || mechStatus || 'not_run');
    const toneMap = {passed: 'ok', failed: 'bad', stale: 'bad', unverified: 'warn', not_run: 'warn'};
    const badgeMap = {
      passed: '独立 3D FEA 已验收 (engineering_accepted=true)',
      failed: '独立 3D FEA 校核不通过',
      stale: 'FEA 证据已失效 (几何/工况已变更)',
      unverified: 'FEA 未收敛或待复核',
      not_run: '未运行独立 3D FEA',
    };
    return {
      status: st,
      tone: toneMap[st] || 'warn',
      badge: badgeMap[st] || st,
      accepted: Boolean(fv?.engineering_accepted),
      converged: Boolean(fv?.mesh_converged),
    };
  }

  function summarizeFeaRedesign(rh) {
    if (!rh || typeof rh !== 'object' || !Array.isArray(rh.iterations) || !rh.iterations.length) {
      return {available: false, tone: 'neutral', badge: '-'};
    }
    if (rh.status === 'passed' && rh.converged_to_accepted) {
      return {
        available: true,
        tone: 'ok',
        badge: `3D FEA 闭环自动优化已通过（第 ${rh.iterations_executed} 轮放行 ${rh.accepted_candidate_id}）`,
      };
    }
    if (rh.status === 'infeasible_after_fea') {
      return {
        available: true,
        tone: 'bad',
        badge: `包络/质量上限内无 3D FEA 可行升规解（执行 ${rh.iterations_executed} 轮，拒绝静默降标）`,
      };
    }
    return {
      available: true,
      tone: 'warn',
      badge: `3D FEA 闭环已达上限（${rh.iterations_executed}/${rh.max_iterations} 轮）`,
    };
  }

  function formatOptimizationDelta(deltaPct) {
    if (deltaPct === null || deltaPct === undefined || !Number.isFinite(Number(deltaPct))) return '-';
    const n = Number(deltaPct);
    if (Math.abs(n) < 0.005) return '0.00% (基准)';
    if (n < 0) return `${n.toFixed(2)}% (减重)`;
    return `+${n.toFixed(2)}% (增重)`;
  }

  function formatOriginLabel(origin) {
    const map = {
      user_stated: '原句直提',
      user_form_confirmed: '表单确认',
      user_confirmed_assumption: '用户显式采纳基准',
    };
    return map[String(origin || '')] || String(origin || '-');
  }

  function summarizeOpenDomainSource(bp) {
    if (!bp || typeof bp !== 'object') return null;
    const isAsm = bp.kind === 'assembly';
    if (bp.synthesis_source === 'ai_llm') {
      return {
        badge: isAsm
          ? `AI 开放域多件装配合成 (${bp.ai_model_used || 'LLM'})`
          : `AI 开放域合成 (${bp.ai_model_used || 'LLM'})`,
        tone: 'pareto',
        fallback: null,
        isAssembly: isAsm,
      };
    }
    return {
      badge: isAsm ? '本地零额度开放域多件装配编译器' : '本地零额度开放域参数化合成',
      tone: bp.ai_fallback_reason ? 'warn' : 'ok',
      fallback: bp.ai_fallback_reason || null,
      isAssembly: isAsm,
    };
  }

  function buildClarifyPayload(answerText, formValues, confirmDefaults) {
    const structured = {};
    if (formValues && typeof formValues === 'object') {
      for (const [k, v] of Object.entries(formValues)) {
        const s = String(v ?? '').trim();
        if (s !== '') structured[k] = s;
      }
    }
    return {
      answer_text: String(answerText ?? '').trim(),
      structured_answers: structured,
      confirm_defaults_for_remaining: Boolean(confirmDefaults),
    };
  }

  function formatKV(obj) {
    if (!obj || typeof obj !== 'object') return '-';
    return Object.entries(obj).map(([k, v]) => `${k}=${v}`).join(', ');
  }

  function esc(s) {
    return String(s ?? '').replace(/[&<>"']/g, c => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }

  function mount(deps) {
    const doc = deps.document;
    const $ = id => doc.getElementById(id);

    const state = {
      examples: [],
      session: null,
      finalPlan: null,
      busy: false,
      loaded: false,
    };

    function setStatus(msg, isError = false) {
      const el = $('l1Status');
      if (!el) return;
      el.textContent = msg;
      el.dataset.tone = isError ? 'error' : 'info';
    }

    function setStep(idx) {
      const steps = $('l1Steps')?.querySelectorAll('li') || [];
      steps.forEach((li, i) => {
        if (i === idx) li.setAttribute('aria-current', 'step');
        else li.removeAttribute('aria-current');
      });
    }

    async function apiJson(url, opts = {}) {
      const res = await fetch(url, {
        ...opts,
        headers: {...HDR, 'Content-Type': 'application/json', ...(opts.headers || {})},
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || data.message || `HTTP ${res.status}`);
      }
      return data;
    }

    function renderExamples() {
      const wrap = $('l1ExampleChips');
      if (!wrap) return;
      wrap.replaceChildren();
      for (const ex of state.examples) {
        const btn = doc.createElement('button');
        btn.type = 'button';
        btn.className = 'l1-example-chip';
        btn.innerHTML = `<strong>${esc(ex.title)}</strong><small>${esc(ex.tag || '')}</small>`;
        btn.title = ex.prompt;
        btn.addEventListener('click', () => {
          const inp = $('l1PromptInput');
          if (inp) inp.value = ex.prompt;
          setStatus(`已填入示例「${ex.title}」，点击「解析工程需求」开始等级 1 闭环。`);
        });
        wrap.append(btn);
      }
    }

    async function refreshHistory() {
      const list = $('l1HistoryList');
      if (!list) return;
      try {
        const data = await apiJson('/api/workbench/language-designs');
        const rows = data.sessions || [];
        list.replaceChildren();
        if (!rows.length) {
          list.innerHTML = '<li class="note">暂无已保存的等级 1 语言设计记录。</li>';
          return;
        }
        for (const r of rows) {
          const li = doc.createElement('li');
          const sum = summarizeSessionStatus({status: r.status});
          const btn = doc.createElement('button');
          btn.type = 'button';
          btn.className = 'text-link';
          btn.textContent = `${r.session_id} · ${r.case_title || '未定方案'} · ${sum.text} · ${r.original_prompt || ''}`;
          btn.addEventListener('click', async () => {
            try {
              const full = await apiJson(`/api/workbench/language-designs/${encodeURIComponent(r.session_id)}`);
              renderSession(full.session, full.final_plan || null);
              setStatus(`已载入语言设计会话 ${r.session_id}。`);
            } catch (err) {
              setStatus(`载入会话失败：${err.message}`, true);
            }
          });
          li.append(btn);
          list.append(li);
        }
      } catch (err) {
        list.innerHTML = `<li class="note">读取历史记录失败：${esc(err.message)}</li>`;
      }
    }

    function renderSession(session, finalPlan) {
      if (session?.session_id !== state.session?.session_id) {
        if ($('l1ClarifyText')) $('l1ClarifyText').value = '';
        if ($('l1ConfirmDefaults')) $('l1ConfirmDefaults').checked = false;
      }
      state.session = session;
      if (finalPlan !== undefined) state.finalPlan = finalPlan;
      const sum = summarizeSessionStatus(session);
      setStep(sum.stepIndex);

      const stageWrap = $('l1SessionArea');
      if (stageWrap) stageWrap.hidden = !session;
      if (!session) return;

      // 1. Header & Scheme Selection Card
      const sc = session.scheme_selection || {};
      const hdr = $('l1SchemeSummary');
      if (hdr) {
        const altHtml = (sc.alternatives || []).slice(0, 4).map(a =>
          `<li><code>${esc(a.case_id)}</code> · ${esc(a.title)}（匹配分 ${esc(a.score)}）</li>`
        ).join('');
        const mechStat = String(session.mechanical_status || 'not_run');
        const mechTone = mechStat === 'passed' ? 'ok' : (mechStat === 'failed' || mechStat === 'stale' ? 'bad' : 'warn');
        hdr.innerHTML = `
          <div class="case-summary-bar">
            <span><strong>会话编号：</strong><code>${esc(session.session_id)}</code></span>
            <span class="case-pill tone-${esc(sum.tone)}">${esc(sum.text)}</span>
            <span><strong>选定方案：</strong>${esc(sc.case_title || '待定')}（<code>${esc(sc.case_id || '-')}</code> · 置信度 ${esc(sc.confidence ?? 0)}）</span>
            <span class="case-pill tone-${mechTone}">mechanical_status: ${esc(mechStat)}${session.engineering_accepted ? ' · 已工程放行' : ''}</span>
          </div>
          <p class="note" style="margin:8px 0 4px"><strong>方案选型理由：</strong>${esc(sc.rationale || '-')}</p>
          ${altHtml ? `<details class="note"><summary>查看候选路由评分明细</summary><ul style="margin:4px 0 0 18px">${altHtml}</ul></details>` : ''}
        `;
      }

      // 2. Requirement Provenance Ledger
      const ledgerBody = $('l1LedgerBody');
      if (ledgerBody) {
        ledgerBody.replaceChildren();
        const rows = session.requirement_ledger || [];
        if (!rows.length) {
          ledgerBody.innerHTML = '<tr><td colspan="6" class="note">尚未提取到确定工况数值，请在下方澄清区补充载荷、材料或接口条件。</td></tr>';
        } else {
          for (const row of rows) {
            const tr = doc.createElement('tr');
            const origTone = row.origin === 'user_confirmed_assumption' ? 'warn' : 'ok';
            tr.innerHTML = `
              <td>R${esc(row.turn)}</td>
              <td><code>${esc(row.bucket)}.${esc(row.key)}</code></td>
              <td><strong>${esc(row.value)}</strong></td>
              <td>${esc(row.quote || '')}</td>
              <td>${esc(row.note || '-')}</td>
              <td><span class="case-pill tone-${origTone}">${esc(formatOriginLabel(row.origin))}</span></td>
            `;
            ledgerBody.append(tr);
          }
        }
      }

      // 3. Missing Questions / Interactive Clarification Card
      const clarifyCard = $('l1ClarifyCard');
      const missing = session.missing_questions || [];
      if (clarifyCard) {
        clarifyCard.hidden = !sum.canClarify;
        const title = clarifyCard.querySelector('h2');
        if (title) title.textContent = missing.length
          ? `还需要确认 ${missing.length} 项工况`
          : '补充或更正参数（可选）';
        const defaults = $('l1ConfirmDefaults');
        if (defaults) {
          const canAdopt = missing.some(q => !['route', 'drive'].includes(q.bucket) && !q.requires_choice);
          defaults.disabled = !canAdopt;
          if (!canAdopt) defaults.checked = false;
          const label = defaults.closest('label');
          if (label) label.hidden = !canAdopt;
        }
        if ($('l1ClarifySubmitBtn')) $('l1ClarifySubmitBtn').textContent = missing.length ? '提交回答' : '更新需求';
        if ($('l1ClarifyText')) $('l1ClarifyText').placeholder = missing.length
          ? missing[0].question
          : '例如：伸出改为 90 mm，或轴承改为 6206';
        const qWrap = $('l1MissingQuestions');
        if (qWrap) {
          qWrap.replaceChildren();
          if (missing.length > 0) {
            for (const q of missing) {
              const fullKey = `${q.bucket}.${q.key}`;
              const box = doc.createElement('div');
              box.className = 'l1-question-box';
              const sugs = (q.suggestions || []).map(s =>
                `<button type="button" class="l1-sug-chip" data-qkey="${esc(fullKey)}" data-val="${esc(s)}">${esc(s)}</button>`
              ).join('');
              box.innerHTML = `
                <div class="l1-q-title"><strong>${esc(q.question)}</strong></div>
                <div class="note" style="margin:2px 0 6px">工程依据：${esc(q.rationale || '')}</div>
                <div class="l1-q-input-row">
                  <input type="text" class="l1-struct-input" data-qkey="${esc(fullKey)}" aria-label="${esc(q.question)}" placeholder="输入答案或选择建议值">
                  <div class="l1-sug-wrap">${sugs}</div>
                </div>
              `;
              box.querySelectorAll('.l1-sug-chip').forEach(ch => {
                ch.addEventListener('click', () => {
                  const inp = box.querySelector('.l1-struct-input');
                  if (inp) inp.value = ch.dataset.val || '';
                });
              });
              qWrap.append(box);
            }
          }
        }
      }

      // 4. Optimization Controls, Open-Domain Blueprint Card & History
      const optBtn = $('l1OptimizeBtn');
      if (optBtn) optBtn.disabled = !sum.canOptimize || state.busy;

      const bpBox = $('l1OpenBlueprintBox');
      const bp = session.open_domain_blueprint;
      if (bpBox) {
        if (!bp) {
          bpBox.hidden = true;
        } else {
          bpBox.hidden = false;
          const srcInfo = summarizeOpenDomainSource(bp);
          const partChips = Array.isArray(bp.part_names) && bp.part_names.length
            ? `<p class="note" style="margin:4px 0 0"><strong>子件清单：</strong>${bp.part_names.map(p => `<span class="case-pill tone-neutral">${esc(p)}</span>`).join(' ')}</p>`
            : '';
          const motionLine = bp.motion_summary
            ? `<p class="note" style="margin:4px 0 0"><strong>运动扫掠核验：</strong>${esc(bp.motion_summary)}</p>`
            : '';
          bpBox.innerHTML = `
            <div class="case-summary-bar" style="background:#eef2ff;border-color:#c7d2fe">
              <span class="case-pill tone-${esc(srcInfo.tone)}">${esc(srcInfo.badge)}</span>
              <span><strong>开放域概念：</strong>${esc(bp.concept_name || '-')}</span>
              <span><strong>解析传力模型：</strong><code>${esc(bp.load_path_model || '-')}</code></span>
            </div>
            <p class="note" style="margin:6px 0 0"><strong>合成设计依据：</strong>${esc(bp.design_rationale || '-')}</p>
            ${partChips}
            ${motionLine}
            ${srcInfo.fallback ? `<p class="note" style="margin:4px 0 0;color:#92400e"><strong>回退提示：</strong>${esc(srcInfo.fallback)}</p>` : ''}
          `;
        }
      }

      const optSection = $('l1OptResultWrap');
      const hist = session.optimization_history || [];
      if (optSection) optSection.hidden = hist.length === 0;

      const optBody = $('l1OptHistoryBody');
      if (optBody) {
        optBody.replaceChildren();
        for (const h of hist) {
          const tr = doc.createElement('tr');
          const dStr = formatOptimizationDelta(h.delta_mass_vs_r1_pct);
          const bot = (h.dominant_bottlenecks || []).join(', ') || '-';
          tr.innerHTML = `
            <td><strong>R${esc(h.round)}</strong></td>
            <td>${esc(h.strategy)}${h.stop_reason ? `<div class="note">${esc(h.stop_reason)}</div>` : ''}</td>
            <td>${esc(h.evaluated)} / <strong>${esc(h.feasible)}</strong> / ${esc(h.rejected)}</td>
            <td><code>${esc(h.best_candidate_id || '-')}</code><br><small>${esc(formatKV(h.best_overrides))}</small></td>
            <td>${h.best_mass_kg != null ? `<strong>${esc(h.best_mass_kg)} kg</strong>` : '-'}</td>
            <td>${esc(dStr)}</td>
            <td>${h.best_sf != null ? esc(h.best_sf) : '-'}</td>
            <td><small><code>${esc(bot)}</code></small></td>
          `;
          optBody.append(tr);
        }
      }

      // 5. Infeasibility Card vs Winning Candidate + Native Verification Card
      const infCard = $('l1InfeasibleCard');
      const winCard = $('l1WinnerCard');
      if (session.status === 'infeasible' && session.infeasibility_report) {
        if (infCard) {
          infCard.hidden = false;
          const inf = session.infeasibility_report;
          const codes = (inf.dominant_failure_codes || []).map(c => `<span class="case-pill tone-bad">${esc(c)}</span>`).join(' ');
          const sugs = (inf.relaxation_suggestions || []).map(s => `<li>${esc(s)}</li>`).join('');
          infCard.innerHTML = `
            <h3>⛔ 物理约束冲突 · 受控空间内无可行解（拒绝静默放宽）</h3>
            <p>${esc(inf.message || '')}</p>
            <div style="margin:6px 0">${codes}</div>
            <strong>建议物理调整方向：</strong>
            <ul style="margin:6px 0 0 18px">${sugs}</ul>
          `;
        }
        if (winCard) winCard.hidden = true;
      } else if (session.final_summary) {
        if (infCard) infCard.hidden = true;
        if (winCard) winCard.hidden = false;
        const fs = session.final_summary;
        const isAsm = (sc.route_kind === 'assembly');
        if ($('l1DrawPartWrap')) $('l1DrawPartWrap').hidden = isAsm;
        if ($('l1DrawAsmWrap')) $('l1DrawAsmWrap').hidden = !isAsm;

        const winSummary = $('l1WinnerSummary');
        if (winSummary) {
          const extraBadges = [];
          if (fs.key_check && fs.key_check.applicable) {
            extraBadges.push(
              `<span class="case-pill tone-${fs.key_check.passed ? 'ok' : 'bad'}">GB/T 1095 平键 ${esc(fs.key_check.key_spec || '')} · SF=${esc(fs.key_check.safety_factor)}</span>`
            );
          }
          if (fs.weld_check) {
            extraBadges.push(
              `<span class="case-pill tone-${fs.weld_check.passed ? 'ok' : 'bad'}">GB 50017 角焊缝 K=${esc(fs.weld_check.leg_mm)}mm · SF=${esc(fs.weld_check.safety_factor)}</span>`
            );
          }
          if (fs.fit_check && fs.fit_check.computable) {
            extraBadges.push(
              `<span class="case-pill tone-neutral">GB/T 1800 ${esc(fs.fit_check.fit_code)} (${esc(fs.fit_check.fit_kind_zh || fs.fit_check.fit_kind)})</span>`
            );
          }
          const mechNow = String(session.mechanical_status || 'not_run');
          const boundaryHtml = mechNow === 'passed' && session.engineering_accepted
            ? `<p class="note" style="margin:8px 0 0;color:#15803d"><strong>工程验收状态：</strong>已通过独立 3D 二次四面体有限元（Gmsh+SciPy <code>C3D10</code> · 3 级网格收敛 ≤ 2.0% · <code>sw_solver_calls = 0</code>），<code>mechanical_status = passed</code>，<code>engineering_accepted = true</code>。</p>`
            : `<p class="note" style="margin:8px 0 0">边界声明：当前仅为解析力学初算与国标/几何前置校核，<code>mechanical_status = ${esc(mechNow)}</code>；真机建模后可点击「🔬 运行独立 3D 有限元校核 (Gmsh+C3D10)」完成 M3/M4 闭环。</p>`;
          winSummary.innerHTML = `
            <div class="case-summary-bar">
              <span><strong>最优候选：</strong><code>${esc(fs.recommended_candidate_id)}</code>（<code>${esc(formatKV(fs.overrides))}</code>）</span>
              <span><strong>估算质量：</strong><strong>${esc(fs.estimated_mass_kg)} kg</strong>（较首轮 ${esc(formatOptimizationDelta(fs.mass_improvement_pct))}）</span>
              <span><strong>最大应力：</strong>${esc(fs.max_stress_mpa)} MPa</span>
              <span><strong>安全系数：</strong>${esc(fs.safety_factor)}</span>
              <span><strong>包络尺寸：</strong>${esc((fs.envelope_mm || []).join(' × '))} mm</span>
            </div>
            ${extraBadges.length ? `<div style="margin-top:6px;display:flex;gap:6px;flex-wrap:wrap">${extraBadges.join('')}</div>` : ''}
            ${boundaryHtml}
          `;
        }

        const buildBtn = $('l1BuildBtn');
        if (buildBtn) {
          buildBtn.disabled = !sum.canBuild || state.busy || Boolean(deps.isNativeBlocked?.());
          buildBtn.title = deps.isNativeBlocked?.() ? '请先在顶部绑定 SolidWorks PID 后执行真机建模' : '';
        }

        const feaBtn = $('l1RunFeaBtn');
        if (feaBtn) {
          const canRunFea = Boolean(session.native_verification?.ok && session.final_design_id);
          feaBtn.hidden = !canRunFea;
          feaBtn.disabled = !canRunFea || state.busy;
        }

        const redesignBtn = $('l1FeaRedesignBtn');
        if (redesignBtn) {
          const canRedesign = Boolean(session.final_design_id && fs.recommended_candidate_id);
          redesignBtn.hidden = !canRedesign;
          redesignBtn.disabled = !canRedesign || state.busy;
        }

        const openL2Btn = $('l1OpenInL2Btn');
        if (openL2Btn) openL2Btn.hidden = !session.final_design_id;

        const promBtn = $('l1PromoteCaseBtn');
        const promStat = $('l1PromoteStatus');
        const canPromote = Boolean(session.final_design_id && fs.recommended_candidate_id);
        if (promBtn) {
          promBtn.hidden = !canPromote;
          promBtn.disabled = state.busy;
          promBtn.textContent = isAsm ? '★ 沉淀主件为等级 2 可复用案例' : '★ 沉淀为等级 2 可复用案例';
        }
        if (promStat) {
          if (session.promoted_case) {
            promStat.hidden = false;
            promStat.textContent = `★ 已沉淀至等级 2 可复用案例库：${session.promoted_case.title}（${session.promoted_case.case_id}，含 ${session.promoted_case.parametric_var_count} 项可参变变量）`;
          } else {
            promStat.hidden = true;
          }
        }

        // Native verification readout & 4-views preview
        const nbWrap = $('l1NativeVerifyBox');
        const nb = session.native_verification;
        if (nbWrap) {
          if (!nb) {
            nbWrap.hidden = true;
          } else {
            nbWrap.hidden = false;
            const did = session.final_design_id;
            const cid = fs.recommended_candidate_id;
            const viewsUrl = nb.views_sheet_path && did && cid
              ? `/api/workbench/case-designs/${encodeURIComponent(did)}/candidates/${encodeURIComponent(cid)}/files/views?t=${Date.now()}`
              : null;
            const slddrwUrl = nb.slddrw_path && did && cid
              ? `/api/workbench/case-designs/${encodeURIComponent(did)}/candidates/${encodeURIComponent(cid)}/files/slddrw`
              : null;
            const nativeUrl = nb.native_path && did && cid
              ? `/api/workbench/case-designs/${encodeURIComponent(did)}/candidates/${encodeURIComponent(cid)}/files/native`
              : null;
            const zipUrl = nb.zip_path && did && cid
              ? `/api/workbench/case-designs/${encodeURIComponent(did)}/candidates/${encodeURIComponent(cid)}/files/zip`
              : null;
            const asmExtra = nb.kind === 'assembly'
              ? ` · 装配核验：<strong>${esc(nb.part_count)} 件 / ${esc(nb.mate_count)} 配合 / ${esc(nb.motion_pose_count)} 姿态 / 误差 ${esc(nb.motion_max_pos_err_mm)} mm / 干涉 ${esc(nb.interference_count)} / 便携重开 ${esc(nb.reopen_verified)}</strong>`
              : '';
            nbWrap.innerHTML = `
              <div class="case-summary-bar" style="background:#f0fdf4;border-color:#86efac">
                <span class="case-pill tone-ok">SolidWorks 2024 真机建模已验收</span>
                <span>实测质量：<strong>${esc(nb.measured_mass_kg)} kg</strong>（体积误差 ${esc(nb.volume_error_pct)}%）</span>
                <span>外形尺寸：${esc((nb.dims_mm || []).join(' × '))} mm</span>
                <span>耗时：${esc(nb.elapsed_s)} s${asmExtra}</span>
              </div>
              <div class="row" style="margin-top:8px;gap:10px;flex-wrap:wrap">
                ${nativeUrl ? `<a class="button" href="${esc(nativeUrl)}" download>下载原生 ${nb.kind === 'assembly' ? '.SLDASM' : '.SLDPRT'}</a>` : ''}
                ${slddrwUrl ? `<a class="button" href="${esc(slddrwUrl)}" download>下载国标工程图 (.SLDDRW)</a>` : ''}
                ${zipUrl ? `<a class="button" href="${esc(zipUrl)}" download>下载便携总装包 (.zip)</a>` : ''}
                <span class="note">SHA-256: <code>${esc(String(nb.native_sha256 || '').slice(0, 16))}…</code></span>
              </div>
              ${viewsUrl ? `<figure class="case-view-card" style="margin-top:10px;max-width:720px"><figcaption>SolidWorks 真实导模四视图（${esc(cid)} · ${esc(nb.measured_mass_kg)} kg）</figcaption><img src="${esc(viewsUrl)}" alt="四视图预览" onclick="window.open(this.src,'_blank')"></figure>` : ''}
            `;
          }
        }

        // Independent 3D C3D10 FEA verification box
        const feaWrap = $('l1FeaVerifyBox');
        const fv = session.fea_verification;
        if (feaWrap) {
          if (!fv) {
            feaWrap.hidden = true;
            feaWrap.replaceChildren();
          } else {
            feaWrap.hidden = false;
            const fsum = summarizeFeaVerification(fv, session.mechanical_status);
            const did = session.final_design_id;
            const cid = fs.recommended_candidate_id;
            const baseDl = did && cid
              ? `/api/workbench/case-designs/${encodeURIComponent(did)}/candidates/${encodeURIComponent(cid)}/files`
              : null;
            const stressUrl = fv.stress_views_path && baseDl ? `${baseDl}/fea_views?t=${Date.now()}` : null;
            const receiptUrl = fv.receipt_path && baseDl ? `${baseDl}/fea_receipt` : null;
            const levels = Array.isArray(fv.mesh_levels) ? fv.mesh_levels : [];
            const lvlTable = levels.length ? `
              <div class="case-table-wrap" style="margin-top:8px">
                <table class="case-table">
                  <thead>
                    <tr><th>层级</th><th>网格尺寸(mm)</th><th>C3D10单元</th><th>DOFs</th><th>最大位移(mm)</th><th>工程 Von Mises(MPa)</th><th>位移变化%</th><th>应力变化%</th><th>力平衡残差</th></tr>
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
                      </tr>
                    `).join('')}
                  </tbody>
                </table>
              </div>
            ` : '';
            const ma = fv.modal_analysis || {};
            const modalPill = Array.isArray(ma.modes) && ma.modes.length
              ? `<span class="case-pill tone-${fv.modal_passed === false ? 'bad' : 'ok'}">3D 模态：${esc(ma.modes.map(m => `f${m.mode}=${m.freq_hz}Hz(${m.dominant_axis})`).join(' / '))}${ma.excitation_hz ? ` · 激励 ${esc(ma.excitation_hz)}Hz(${esc(ma.resonance_ratio ?? '-')}x)` : ''}</span>`
              : '';
            feaWrap.innerHTML = `
              <div class="case-summary-bar" style="${fsum.tone === 'ok' ? 'background:#f0fdf4;border-color:#86efac' : (fsum.tone === 'bad' ? 'background:#fef2f2;border-color:#fca5a5' : '')}">
                <span class="case-pill tone-${fsum.tone}">${esc(fsum.badge)}</span>
                <span>工程 Von Mises：<strong>${esc(fv.fea_max_stress_mpa ?? '-')} MPa</strong></span>
                <span>安全系数：<strong>${esc(fv.fea_safety_factor ?? '-')}</strong></span>
                <span>最大位移：<strong>${esc(fv.fea_max_displacement_mm ?? '-')} mm</strong></span>
                ${modalPill}
                <span>网格收敛：<strong>${fv.mesh_converged ? '已收敛 (≤2%)' : '未收敛'}</strong>（Δu=${esc(fv.disp_change_pct ?? '-')}% / Δσ=${esc(fv.stress_change_pct ?? '-')}%）</span>
                <span><code>sw_solver_calls=${esc(fv.sw_solver_calls ?? 0)}</code></span>
              </div>
              ${fv.joint_model ? `<p class="note" style="margin:6px 0 0"><strong>装配界面模型：</strong><code>${esc(fv.joint_model)}</code></p>` : ''}
              ${fv.bc_summary ? `<p class="note" style="margin:4px 0 0"><strong>边界与载荷：</strong>${esc(fv.bc_summary)}</p>` : ''}
              ${fv.issues?.length ? `<p class="note" style="margin:4px 0 0;color:#b91c1c"><strong>拦截项：</strong>${esc(fv.issues.join(', '))}</p>` : ''}
              <div class="row" style="margin-top:8px;gap:10px;flex-wrap:wrap">
                ${receiptUrl ? `<a class="button" href="${esc(receiptUrl)}" download>下载 3D FEA 完整回执 (.json)</a>` : ''}
                ${stressUrl ? `<a class="button" href="${esc(baseDl + '/fea_views')}" target="_blank" rel="noopener">新标签查看应力云图 (.png)</a>` : ''}
                ${fv.disk_total_kb != null ? `<span class="note">本次 FEA 占盘仅 <strong>${esc(fv.disk_total_kb)} KB</strong>（全内存零草稿）</span>` : ''}
              </div>
              ${lvlTable}
              ${stressUrl ? `<figure class="case-view-card" style="margin-top:10px;max-width:740px"><figcaption>独立 3D C3D10 Von Mises 应力云图四视图（${esc(cid)} · ${esc(fv.fea_max_stress_mpa ?? '-')} MPa · SF=${esc(fv.fea_safety_factor ?? '-')}${fv.first_natural_freq_hz != null ? ` · f₁=${esc(fv.first_natural_freq_hz)} Hz` : ''}）</figcaption><img src="${esc(stressUrl)}" alt="3D Von Mises 应力云图" onclick="window.open('${esc(baseDl + '/fea_views')}','_blank')"></figure>` : ''}
            `;
          }
        }

        // Autonomous 3D FEA redesign trajectory box
        const rdWrap = $('l1FeaRedesignBox');
        const rh = session.fea_redesign_history;
        if (rdWrap) {
          const rsum = summarizeFeaRedesign(rh);
          if (!rsum.available) {
            rdWrap.hidden = true;
            rdWrap.replaceChildren();
          } else {
            rdWrap.hidden = false;
            rdWrap.innerHTML = `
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
                        <td><code>${esc(formatKV(it.overrides))}</code></td>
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
        }
      } else {
        if (infCard) infCard.hidden = true;
        if (winCard) winCard.hidden = true;
      }

      // 6. Report & M5 Delivery ZIP links
      const sidEnc = encodeURIComponent(session.session_id);
      if ($('l1DeliveryZipLink')) $('l1DeliveryZipLink').href = `/api/workbench/language-designs/${sidEnc}/delivery-zip`;
      if ($('l1ReportMdLink')) $('l1ReportMdLink').href = `/api/workbench/language-designs/${sidEnc}/report?format=md`;
      if ($('l1ReportJsonLink')) $('l1ReportJsonLink').href = `/api/workbench/language-designs/${sidEnc}/report?format=json`;
    }

    async function handleParse() {
      if (state.busy) return;
      const prompt = String($('l1PromptInput')?.value || '').trim();
      if (!prompt) {
        setStatus('请先输入功能与工况描述，或点击上方示例快速填入。', true);
        return;
      }
      const routeMode = String($('l1RouteMode')?.value || 'auto');
      const synthMode = String($('l1SynthMode')?.value || 'auto');
      state.busy = true;
      setStatus('正在解析自然语言需求、换算工程单位并校验缺失工况…');
      try {
        const res = await apiJson('/api/workbench/language-designs', {
          method: 'POST',
          body: JSON.stringify({prompt, route_mode: routeMode, synthesis_mode: synthMode}),
        });
        renderSession(res.session, res.final_plan || null);
        const pending = res.session.missing_questions || [];
        setStatus(pending.length
          ? pending[0].question
          : `已识别「${res.session.scheme_selection?.case_title}」，请核对参数，可直接启动优化。`
        );
        await refreshHistory();
      } catch (err) {
        setStatus(`解析失败：${err.message}`, true);
      } finally {
        state.busy = false;
        if (state.session) renderSession(state.session);
      }
    }

    async function handleClarify() {
      if (state.busy || !state.session) return;
      const formValues = {};
      doc.querySelectorAll('#l1MissingQuestions .l1-struct-input').forEach(inp => {
        if (inp.dataset.qkey && inp.value.trim()) formValues[inp.dataset.qkey] = inp.value.trim();
      });
      const payload = buildClarifyPayload(
        $('l1ClarifyText')?.value || '',
        formValues,
        Boolean($('l1ConfirmDefaults')?.checked),
      );
      if (!payload.answer_text && !Object.keys(payload.structured_answers).length && !payload.confirm_defaults_for_remaining) {
        setStatus('请填写要补充或更正的参数。', true);
        return;
      }
      const submitted = state.session;
      state.busy = true;
      setStatus('正在记录澄清回复并复核需求台账…');
      try {
        const res = await apiJson(`/api/workbench/language-designs/${encodeURIComponent(state.session.session_id)}/clarify`, {
          method: 'POST',
          body: JSON.stringify(payload),
        });
        if (submitted !== state.session) return;
        const history = res.session.clarification_history || [];
        const last = history[history.length - 1];
        if (last?.extracted_count === 0 && submitted.scheme_selection?.case_id === res.session.scheme_selection?.case_id
            && !res.session.bearing_options?.length && !Object.keys(formValues).length) {
          setStatus(res.session.missing_questions?.[0]?.question || '未识别到更正，请写明参数名和单位。', true);
          return;
        }
        if ($('l1ClarifyText')) $('l1ClarifyText').value = '';
        if ($('l1ConfirmDefaults')) $('l1ConfirmDefaults').checked = false;
        renderSession(res.session, null);
        const next = res.session.missing_questions?.[0];
        setStatus(next ? next.question : '关键参数已齐，请核对需求台账后启动优化。');
        await refreshHistory();
      } catch (err) {
        if (state.session === submitted) setStatus(`澄清提交失败：${err.message}`, true);
      } finally {
        state.busy = false;
        // Keep typed answers intact on validation errors.
        if (state.session && state.session !== submitted) renderSession(state.session);
      }
    }

    async function handleOptimize() {
      if (state.busy || !state.session) return;
      if (!$('l1ClarifyCard')?.hidden && $('l1ClarifyText')?.value?.trim()) {
        setStatus('有尚未提交的更正，请先更新需求或清空更正内容。', true);
        return;
      }
      const maxRounds = Number($('l1MaxRounds')?.value || 3);
      const synthMode = String($('l1SynthMode')?.value || 'auto');
      const isOpen = (state.session.scheme_selection?.route_mode === 'open_domain');
      state.busy = true;
      setStatus(isOpen
        ? `正在运行开放域结构合成（${synthMode}）并执行最多 ${maxRounds} 轮受控空间精扫优化…`
        : `正在受控设计空间内执行最多 ${maxRounds} 轮迭代优化与局部精细寻优…`
      );
      try {
        const res = await apiJson(`/api/workbench/language-designs/${encodeURIComponent(state.session.session_id)}/optimize`, {
          method: 'POST',
          body: JSON.stringify({max_rounds: maxRounds, allow_assumptions: false, synthesis_mode: synthMode}),
        });
        renderSession(res.session, res.final_plan || null);
        if (res.session.status === 'infeasible') {
          setStatus('多轮寻优结束：物理约束冲突无可行解，已生成无解诊断与放宽建议（拒绝静默降标）。', true);
        } else {
          const fs = res.session.final_summary || {};
          setStatus(`完成 ${fs.rounds_executed || 1} 轮迭代优化：最优候选 ${fs.recommended_candidate_id}，估算质量 ${fs.estimated_mass_kg} kg（${formatOptimizationDelta(fs.mass_improvement_pct)}），安全系数 ${fs.safety_factor}。`);
        }
        await refreshHistory();
      } catch (err) {
        setStatus(`优化失败：${err.message}`, true);
      } finally {
        state.busy = false;
        if (state.session) renderSession(state.session);
      }
    }

    async function handleBuild() {
      if (state.busy || !state.session) return;
      state.busy = true;
      setStatus('正在调用本地 SolidWorks 2024 执行真机建模、质量/装配核验与国标工程图出图…');
      try {
        const res = await apiJson(`/api/workbench/language-designs/${encodeURIComponent(state.session.session_id)}/build`, {
          method: 'POST',
          body: JSON.stringify({
            draw_part: Boolean($('l1DrawPart')?.checked),
            draw_assembly: Boolean($('l1DrawAssembly')?.checked),
          }),
        });
        renderSession(res.session, res.final_plan || null);
        const nb = res.native_build || {};
        setStatus(`SolidWorks 真机验收完成：实测质量 ${nb.measured_mass_kg} kg（体积误差 ${nb.volume_error_pct}%），耗时 ${nb.elapsed_s} s！`);
        await refreshHistory();
      } catch (err) {
        setStatus(`真机建模失败：${err.message}`, true);
      } finally {
        state.busy = false;
        if (state.session) renderSession(state.session);
      }
    }

    async function handleRunFea() {
      if (state.busy || !state.session) return;
      state.busy = true;
      setStatus('正在运行独立 3D 二次四面体有限元（Gmsh+SciPy C3D10 · 3 级网格收敛校核 · 全内存零草稿盘）…');
      try {
        const res = await apiJson(`/api/workbench/language-designs/${encodeURIComponent(state.session.session_id)}/run-fea`, {
          method: 'POST',
          body: JSON.stringify({}),
        });
        renderSession(res.session, res.final_plan || res.plan || null);
        const aud = res.audit || {};
        const kb = res.receipt?.disk_total_kb ?? aud.disk_total_kb ?? '-';
        setStatus(
          `独立 3D FEA 闭环校核完成：mechanical_status=${aud.mechanical_status} · 工程 Von Mises=${aud.fea_max_stress_mpa} MPa · SF=${aud.fea_safety_factor} · 位移=${aud.fea_max_displacement_mm} mm · 收敛=${aud.mesh_converged}（Δu=${aud.disp_change_pct}% / Δσ=${aud.stress_change_pct}%）· 占盘仅 ${kb} KB！`,
          aud.mechanical_status === 'failed' || aud.mechanical_status === 'stale'
        );
        await refreshHistory();
      } catch (err) {
        setStatus(`独立 3D FEA 校核失败：${err.message}`, true);
      } finally {
        state.busy = false;
        if (state.session) renderSession(state.session);
      }
    }

    async function handleFeaRedesignLoop() {
      if (state.busy || !state.session) return;
      state.busy = true;
      setStatus('正在启动 3D FEA 闭环自动优化（真机建模 → C3D10 静力+模态 → 超标按物理刚度/强度自动升规重算）…');
      try {
        const res = await apiJson(`/api/workbench/language-designs/${encodeURIComponent(state.session.session_id)}/fea-redesign-loop`, {
          method: 'POST',
          body: JSON.stringify({
            max_iterations: 3,
            draw_part: Boolean($('l1DrawPart')?.checked),
            draw_assembly: Boolean($('l1DrawAssembly')?.checked),
          }),
        });
        renderSession(res.session, res.final_plan || null);
        const rh = res.redesign || {};
        setStatus(
          rh.converged_to_accepted
            ? `3D FEA 闭环自动优化通过！第 ${rh.iterations_executed} 轮放行候选 ${rh.accepted_candidate_id}（mechanical_status=passed, engineering_accepted=true）！`
            : `3D FEA 闭环自动优化结束（${rh.status}，${rh.iterations_executed} 轮）：${rh.engineering_advice || '请查看下方轨迹明细。'}`,
          !rh.converged_to_accepted
        );
        await refreshHistory();
      } catch (err) {
        setStatus(`3D FEA 闭环自动优化失败：${err.message}`, true);
      } finally {
        state.busy = false;
        if (state.session) renderSession(state.session);
      }
    }

    async function handlePromoteCase() {
      if (state.busy || !state.session) return;
      state.busy = true;
      setStatus('正在将最优参数化方案沉淀至等级 2 工程案例库…');
      try {
        const res = await apiJson(`/api/workbench/language-designs/${encodeURIComponent(state.session.session_id)}/promote-case`, {
          method: 'POST',
          body: JSON.stringify({}),
        });
        renderSession(res.session);
        const pc = res.promoted_case || {};
        setStatus(`已成功沉淀至等级 2 案例库：「${pc.title}」（${pc.id}），后续可在「案例设计 L2」中直接参变复用！`);
      } catch (err) {
        setStatus(`沉淀案例失败：${err.message}`, true);
      } finally {
        state.busy = false;
        if (state.session) renderSession(state.session);
      }
    }

    $('l1ParseBtn')?.addEventListener('click', handleParse);
    $('l1ClarifySubmitBtn')?.addEventListener('click', handleClarify);
    $('l1OptimizeBtn')?.addEventListener('click', handleOptimize);
    $('l1BuildBtn')?.addEventListener('click', handleBuild);
    $('l1RunFeaBtn')?.addEventListener('click', handleRunFea);
    $('l1FeaRedesignBtn')?.addEventListener('click', handleFeaRedesignLoop);
    $('l1PromoteCaseBtn')?.addEventListener('click', handlePromoteCase);
    $('l1HistoryRefresh')?.addEventListener('click', () => refreshHistory());
    $('l1OpenInL2Btn')?.addEventListener('click', () => {
      if (state.session?.final_design_id && typeof deps.openInCaseDesign === 'function') {
        deps.openInCaseDesign(state.session.final_design_id);
      }
    });

    return {
      open: async () => {
        if (!state.loaded) {
          try {
            const data = await apiJson('/api/workbench/language-designs/examples');
            state.examples = data.examples || [];
            state.loaded = true;
            renderExamples();
          } catch (err) {
            setStatus(`加载等级 1 示例失败：${err.message}`, true);
          }
        }
        await refreshHistory();
        if (!state.session) {
          setStatus('输入自然语言功能与工况需求（或点选下方典型场景），体验「解析→澄清→多轮优化→真机验收→交付包」完整闭环。');
        }
      },
      getState: () => state,
    };
  }

  return {
    summarizeSessionStatus,
    summarizeFeaVerification,
    summarizeFeaRedesign,
    summarizeOpenDomainSource,
    formatOptimizationDelta,
    formatOriginLabel,
    buildClarifyPayload,
    mount,
  };
}));
