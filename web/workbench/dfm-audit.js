/* Industrial Multi-Process DFM Audit UI Module (v3.6.0)
 * UMD-compatible for both browser workbench and Node UI verification tests.
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.workbenchDfmAudit = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  function esc(s) {
    return String(s ?? '').replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }

  function gradeTone(grade) {
    if (grade === 'READY_FOR_QUOTE') return 'ok';
    if (grade === 'NEEDS_DFM_POLISH') return 'warn';
    return 'bad';
  }

  function severityTone(sev) {
    if (sev === 'FAIL') return 'bad';
    if (sev === 'WARN') return 'warn';
    return 'info';
  }

  function renderDfmReportHtml(report) {
    if (!report || typeof report !== 'object') {
      return '<p class="note">暂无 DFM 体检结果。</p>';
    }
    const tone = gradeTone(report.grade);
    const gm = report.geometry_metrics || null;
    const findings = Array.isArray(report.findings) ? report.findings : [];

    let brepStrip = '';
    if (gm) {
      const bb = Array.isArray(gm.bbox_mm) ? gm.bbox_mm.join(' × ') : '-';
      brepStrip = `
        <div class="dfm-metrics-grid">
          <div class="dfm-metric"><span>3D 外包络 (mm)</span><strong>${esc(bb)}</strong></div>
          <div class="dfm-metric"><span>估算净重</span><strong>${esc(gm.estimated_mass_kg)} kg</strong></div>
          <div class="dfm-metric"><span>毛坯材料利用率</span><strong>${esc(gm.material_utilization_pct)}% (${esc(gm.buy_to_fly_ratio)}:1)</strong></div>
          <div class="dfm-metric"><span>实测内孔 / 锐利内棱</span><strong>${esc(gm.internal_hole_count)} 孔 / ${esc(gm.concave_sharp_edge_count)} 棱</strong></div>
          <div class="dfm-metric"><span>零拔模侧壁占比</span><strong>${esc(gm.zero_draft_wall_pct)}%</strong></div>
        </div>
      `;
    }

    let tableHtml = '<p class="note" style="margin:8px 0 0">未检出工艺风险或不可加工缺陷，满足当前工艺 DFM 基线。</p>';
    if (findings.length) {
      const rows = findings.map((f) => `
        <tr>
          <td><span class="case-pill tone-${severityTone(f.severity)}">${esc(f.severity)}</span></td>
          <td><code>${esc(f.code)}</code></td>
          <td><strong>${esc(f.title)}</strong><br><small>${esc(f.message)}</small></td>
          <td>${esc(f.actual || '-')}<br><small>限值: ${esc(f.limit || '-')}</small></td>
          <td>${esc(f.fix_suggestion || '-')}</td>
        </tr>
      `).join('');
      tableHtml = `
        <table class="case-table dfm-table" style="margin-top:8px">
          <thead>
            <tr><th>级别</th><th>规则码</th><th>工艺诊断</th><th>实测 / 限值</th><th>可执行整改建议</th></tr>
          </thead>
          <tbody>${rows}</tbody>
        </table>
      `;
    }

    return `
      <div class="dfm-summary-bar">
        <span class="dfm-score-badge tone-${tone}">${esc(report.score)} / 100</span>
        <div>
          <strong>${esc(report.process_label || report.process)} · ${esc(report.grade_label || report.grade)}</strong>
          <div class="note">材料: ${esc(report.material || '-')} · FAIL=${esc(report.fail_count ?? 0)} / WARN=${esc(report.warn_count ?? 0)} / INFO=${esc(report.info_count ?? 0)} · sw_solver_calls=0</div>
        </div>
      </div>
      ${brepStrip}
      ${tableHtml}
    `;
  }

  function mountCaseDfmPanel(deps = {}) {
    const doc = deps.document || (typeof document !== 'undefined' ? document : null);
    const fetchFn = deps.fetch || (typeof fetch === 'function' ? fetch.bind(globalThis) : null);
    if (!doc || !fetchFn) return null;
    const $ = (id) => doc.getElementById(id);

    async function runCandidateDfm(designId, candidateId) {
      const proc = $('caseDfmProcess')?.value || 'cnc_machining';
      const pullAxis = $('caseDfmPullAxis')?.value || 'Z';
      const bearingCode = ($('caseDfmBearing')?.value || '').trim();
      const statusEl = $('caseDfmStatus');
      const boxEl = $('caseDfmResultBox');
      if (statusEl) statusEl.textContent = `正在对 ${candidateId} 执行工业级 DFM 体检（${proc}，零 COM）…`;
      try {
        const resp = await fetchFn(
          `/api/workbench/case-designs/${encodeURIComponent(designId)}/candidates/${encodeURIComponent(candidateId)}/dfm-audit`,
          {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              process: proc,
              pull_axis: pullAxis,
              options: bearingCode ? { bearing_code: bearingCode } : {},
            }),
          },
        );
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        if (boxEl) {
          boxEl.hidden = false;
          boxEl.innerHTML = renderDfmReportHtml(data);
        }
        if (statusEl) {
          statusEl.textContent = `候选 ${candidateId} 体检完成：${data.score}/100（${data.grade_label}）。`;
        }
        return data;
      } catch (err) {
        if (statusEl) statusEl.textContent = `DFM 体检失败：${err.message || err}`;
        return null;
      }
    }

    async function runDirectStepDfm() {
      const stepPath = ($('caseDfmStepPath')?.value || '').trim();
      if (!stepPath) {
        if ($('caseDfmStatus')) $('caseDfmStatus').textContent = '请先填写项目 output/ 目录内的 .step 相对路径，或点击上方候选件的「DFM 体检」。';
        return null;
      }
      const proc = $('caseDfmProcess')?.value || 'cnc_machining';
      const pullAxis = $('caseDfmPullAxis')?.value || 'Z';
      const bearingCode = ($('caseDfmBearing')?.value || '').trim();
      const mat = ($('caseMaterialSelect')?.value || '45钢').trim();
      const statusEl = $('caseDfmStatus');
      const boxEl = $('caseDfmResultBox');
      if (statusEl) statusEl.textContent = `正在扫描 3D B-rep STEP 实体（${proc}）…`;
      try {
        const resp = await fetchFn('/api/workbench/dfm-audit', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            step_path: stepPath,
            process: proc,
            material: mat,
            pull_axis: pullAxis,
            options: bearingCode ? { bearing_code: bearingCode } : {},
          }),
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        if (boxEl) {
          boxEl.hidden = false;
          boxEl.innerHTML = renderDfmReportHtml(data);
        }
        if (statusEl) statusEl.textContent = `STEP B-rep 扫描完成：${data.score}/100（${data.grade_label}）。`;
        return data;
      } catch (err) {
        if (statusEl) statusEl.textContent = `STEP DFM 扫描失败：${err.message || err}`;
        return null;
      }
    }

    $('caseDfmScanStepBtn')?.addEventListener('click', () => runDirectStepDfm());
    return { runCandidateDfm, runDirectStepDfm, renderDfmReportHtml };
  }

  return {
    gradeTone,
    severityTone,
    renderDfmReportHtml,
    mountCaseDfmPanel,
  };
});
