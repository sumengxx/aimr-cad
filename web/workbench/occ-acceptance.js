// Pure frontend logic & XSS-safe renderer for v4.4.2 post-build STEP geometry acceptance
// and deviation-driven bounded AI repair loop (zero external CDN; testable in Node & browser).
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  root.workbenchOccAcceptance = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  function esc(value) {
    return String(value ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function fmtNum(val, digits = 2) {
    if (val === null || val === undefined || val === '') return '—';
    const num = Number(val);
    if (!Number.isFinite(num)) return '—';
    const fixed = Number(num.toFixed(digits));
    return String(fixed);
  }

  function shortSha(sha) {
    const s = String(sha || '').trim();
    return s ? s.slice(0, 10) : '—';
  }

  const FAILURE_CODE_LABELS = {
    EMPTY_STEP: '无有效实体',
    BODY_COUNT_MISMATCH: '实体数量不符',
    AXIS_MISMATCH: '主轴方向错误',
    BOUNDS_MISMATCH: '外包络坐标偏差',
    DIMS_MISMATCH: '三向外形偏差',
    BOSS_STEP_MISMATCH: '外圆台阶缺失/偏轴',
    BOSS_HEIGHT_MISMATCH: '外圆台高度偏差',
    POCKET_MISSING: '盲腔/盲槽缺失',
    POCKET_BOUNDS_MISMATCH: '盲腔平面坐标偏差',
    POCKET_DEPTH_MISMATCH: '盲腔深度偏差',
    HOLE_PCD_MISMATCH: '分度圆孔数/位置不符',
    HOLE_PCD_SPACING: '分度圆孔组未均布',
    HOLE_MISSING: '孔特征缺失/偏轴',
    HOLE_POS_MISMATCH: '孔心坐标偏差',
    HOLE_DIAMETER_MISMATCH: '孔径偏差',
    HOLE_NOT_THROUGH: '通孔未贯通',
    BLIND_HOLE_PIERCED: '盲孔被切穿',
    HOLE_DEPTH_MISMATCH: '盲孔深度偏差',
    THIN_FLOOR: '剩余底厚不足',
    THIN_EDGE_WALL: '孔到边缘壁厚不足',
    THIN_HOLE_LIGAMENT: '相邻孔间壁厚不足',
    THIN_POCKET_WALL: '盲腔侧壁厚不足',
  };

  function failureLabel(code) {
    const key = String(code || '').trim();
    return FAILURE_CODE_LABELS[key] ? `${FAILURE_CODE_LABELS[key]} (${key})` : (key || '几何偏差');
  }

  function buildOccVerifyRequest(opts = {}) {
    const reqText = String(opts.requirementsText || '').trim();
    const geomReqs = (opts.geometryRequirements && typeof opts.geometryRequirements === 'object' && Object.keys(opts.geometryRequirements).length)
      ? opts.geometryRequirements
      : null;
    const readId = String(opts.readId || '').trim();
    const page = Math.max(1, Number(opts.page || 1) || 1);
    const minWall = Number(opts.minWallMm || 0);
    const minFloor = Number(opts.minFloorMm || 0);
    const autoRepair = Boolean(opts.autoRepair);
    const maxRounds = Math.max(1, Math.min(2, Number(opts.maxRepairRounds || 2) || 2));
    const payload = {
      instruction: opts.instruction,
    };
    if (reqText) payload.requirements_text = reqText;
    if (geomReqs) payload.geometry_requirements = geomReqs;
    if (Number.isFinite(minWall) && minWall > 0) payload.min_wall_mm = minWall;
    if (Number.isFinite(minFloor) && minFloor > 0) payload.min_floor_mm = minFloor;
    if (opts.useVerifyEndpoint) {
      payload.auto_repair = autoRepair;
      payload.max_repair_rounds = maxRounds;
      if (readId) {
        payload.read_id = readId;
        payload.page = page;
      }
    }
    return payload;
  }

  function summarizeAcceptance(input) {
    if (!input || typeof input !== 'object') return null;
    // Accept either a build/verify response wrapper ({accepted, acceptance, initial_attempt, repair_history, ...})
    // or a direct /api/workbench/occ-accept response ({passed, status, checks, failures, measurement, ...}).
    const isDirect = ('measurement' in input || 'failures' in input) && !('acceptance' in input);
    const acc = isDirect ? input : (input.acceptance && typeof input.acceptance === 'object' ? input.acceptance : null);
    const buildWarnings = isDirect ? [] : (Array.isArray(input.warnings) ? input.warnings.filter(Boolean) : []);
    const initialAttempt = (!isDirect && input.initial_attempt && typeof input.initial_attempt === 'object')
      ? input.initial_attempt
      : null;
    const repairHistory = (!isDirect && Array.isArray(input.repair_history)) ? input.repair_history : [];
    const repaired = Boolean(!isDirect && input.repaired);
    const repairRounds = Number(!isDirect ? (input.repair_rounds || repairHistory.length || 0) : 0);

    if (!acc && !initialAttempt && !repairHistory.length) {
      return null;
    }

    const meas = (acc && acc.measurement && typeof acc.measurement === 'object') ? acc.measurement : {};
    const checks = Array.isArray(acc?.checks) ? acc.checks : [];
    const failures = Array.isArray(acc?.failures) ? acc.failures : [];
    const reviewItems = Array.isArray(acc?.review_items) ? acc.review_items : [];
    const rawStatus = String(acc?.status || '').toUpperCase();
    const accPassed = acc ? acc.passed : undefined;
    const buildAccepted = isDirect ? accPassed : input.accepted;

    // Engineering honesty gate: NEVER display green PASS when acceptance failed OR build was rejected!
    let state = 'na';
    let badgeText = 'ℹ️ 已生成 STEP · 未提供显式几何需求';
    if (accPassed === false || failures.length > 0 || buildAccepted === false) {
      state = 'fail';
      badgeText = `❌ 独立 STEP 几何验收未通过（已拒收 · ${failures.length || buildWarnings.length || 1} 项偏差）`;
    } else if (rawStatus === 'PASS_WITH_REVIEW' || rawStatus === 'REVIEW_REQUIRED' || reviewItems.length > 0) {
      state = 'review';
      badgeText = rawStatus === 'REVIEW_REQUIRED'
        ? `⚠️ 需人工复核（${reviewItems.length} 项未自动覆盖）`
        : `⚠️ 独立 STEP 主项通过 · ${reviewItems.length} 项需人工复核`;
    } else if (accPassed === true && rawStatus === 'PASS') {
      state = 'pass';
      badgeText = repaired
        ? `✅ AI 偏差修模后独立 STEP 验收通过（${checks.length} 项实测符合）`
        : `✅ 独立 STEP 几何验收通过（${checks.length} 项实测符合）`;
    } else if (rawStatus === 'NOT_APPLICABLE') {
      state = 'na';
      badgeText = 'ℹ️ 独立 STEP 测量完成 · 描述中未提取到可自动校验的显式尺寸';
    }

    const dims = Array.isArray(meas.dims_mm) && meas.dims_mm.length === 3
      ? meas.dims_mm.map((v) => fmtNum(v, 2)).join(' × ') + ' mm'
      : '—';
    const bounds = Array.isArray(meas.bounds_mm) && meas.bounds_mm.length === 6
      ? `[${meas.bounds_mm.slice(0, 3).map((v) => fmtNum(v, 2)).join(', ')}] → [${meas.bounds_mm.slice(3, 6).map((v) => fmtNum(v, 2)).join(', ')}]`
      : '—';
    const ws = meas.wall_summary && typeof meas.wall_summary === 'object' ? meas.wall_summary : {};

    let repairComparison = null;
    if (initialAttempt && (repairRounds > 0 || repairHistory.length > 0)) {
      const initAcc = initialAttempt.acceptance && typeof initialAttempt.acceptance === 'object'
        ? initialAttempt.acceptance
        : null;
      const initFailCodes = Array.isArray(initAcc?.failures)
        ? initAcc.failures.map((f) => String(f?.code || '')).filter(Boolean)
        : [];
      const initDims = Array.isArray(initialAttempt.dims_mm) && initialAttempt.dims_mm.length === 3
        ? initialAttempt.dims_mm.map((v) => fmtNum(v, 2)).join(' × ') + ' mm'
        : '—';
      const rounds = repairHistory.map((r) => ({
        round: Number(r?.round || 0),
        status: String(r?.status || 'unknown'),
        adopted: Boolean(r?.adopted),
        improved: Boolean(r?.improved),
        beforeCodes: Array.isArray(r?.failure_codes_before) ? r.failure_codes_before : [],
        afterCodes: Array.isArray(r?.failure_codes_after) ? r.failure_codes_after : [],
        error: r?.error ? String(r.error) : '',
        l1Issues: Array.isArray(r?.l1_issues)
          ? r.l1_issues.map((i) => String(i?.message || i?.code || '')).filter(Boolean)
          : [],
      }));
      repairComparison = {
        repaired,
        repairRounds,
        initialAccepted: Boolean(initialAttempt.accepted),
        initialError: initialAttempt.error ? String(initialAttempt.error) : '',
        initialFailureCodes: initFailCodes,
        initialDims: initDims,
        initialStepSha: shortSha(initialAttempt.step_sha256),
        finalAccepted: state === 'pass',
        finalFailureCodes: failures.map((f) => String(f?.code || '')).filter(Boolean),
        finalDims: dims,
        finalStepSha: shortSha(input.step_sha256),
        rounds,
      };
    }

    return {
      state,
      status: rawStatus || (state === 'fail' ? 'FAIL' : 'NOT_APPLICABLE'),
      passed: state === 'pass',
      canRepair: state === 'fail',
      badgeText,
      repaired,
      repairRounds,
      bodyCount: meas.body_count ?? null,
      dominantAxis: meas.dominant_axis ? String(meas.dominant_axis).toUpperCase() : '—',
      dimsText: dims,
      boundsText: bounds,
      holeCount: Array.isArray(meas.holes) ? meas.holes.length : 0,
      bossCount: Array.isArray(meas.bosses) ? meas.bosses.length : 0,
      pocketCount: Array.isArray(meas.pockets) ? meas.pockets.length : 0,
      wallSummary: {
        minBlindFloorMm: ws.min_blind_floor_mm ?? null,
        minHoleToEdgeMm: ws.min_hole_to_edge_mm ?? null,
        minHoleToHoleMm: ws.min_hole_to_hole_mm ?? null,
        minPocketSideWallMm: ws.min_pocket_side_wall_mm ?? null,
      },
      checks,
      failures,
      reviewItems,
      buildWarnings,
      repairComparison,
    };
  }

  function renderAcceptanceCardHtml(summary) {
    if (!summary) return '';
    const ws = summary.wallSummary || {};
    const wallChips = [
      ['最小盲底厚', ws.minBlindFloorMm],
      ['孔到边缘', ws.minHoleToEdgeMm],
      ['相邻孔壁厚', ws.minHoleToHoleMm],
      ['盲腔侧壁', ws.minPocketSideWallMm],
    ]
      .filter(([, v]) => v !== null && v !== undefined)
      .map(([lbl, v]) => `<span class="occ-acc-chip">${esc(lbl)}：<strong>${esc(fmtNum(v, 2))} mm</strong></span>`);

    const telemetryHtml = `
      <div class="occ-acc-metrics">
        <span class="occ-acc-chip">实体：<strong>${esc(summary.bodyCount ?? '—')}</strong></span>
        <span class="occ-acc-chip">实测主轴：<strong>${esc(summary.dominantAxis)}</strong></span>
        <span class="occ-acc-chip">三向外形：<strong>${esc(summary.dimsText)}</strong></span>
        <span class="occ-acc-chip">孔 / 盲腔：<strong>${esc(summary.holeCount)} / ${esc(summary.pocketCount)}</strong></span>
        ${wallChips.join('')}
      </div>
      <p class="occ-acc-bounds">实测外包络：<code>${esc(summary.boundsText)}</code></p>
    `;

    let compareHtml = '';
    if (summary.repairComparison) {
      const cmp = summary.repairComparison;
      const beforeTags = cmp.initialFailureCodes.length
        ? cmp.initialFailureCodes.map((c) => `<code>${esc(c)}</code>`).join(' ')
        : (cmp.initialError ? esc(cmp.initialError) : '—');
      const afterTags = cmp.finalFailureCodes.length
        ? cmp.finalFailureCodes.map((c) => `<code>${esc(c)}</code>`).join(' ')
        : '0 项偏差';
      const roundRows = cmp.rounds.map((r) => {
        const stateLabel = r.status === 'passed'
          ? '已通过自动检查'
          : (r.adopted ? '↗ 偏差缩小' : (r.status === 'audit_failed' ? '⛔ L1/Schema 拦截' : '⚠️ 未通过'));
        const detail = r.l1Issues.length
          ? r.l1Issues.join('；')
          : (r.error || (r.afterCodes.length ? `剩余偏差：${r.afterCodes.join(', ')}` : '本轮未报告自动检查偏差'));
        return `<li>第 ${esc(r.round)} 轮 · <strong>${esc(stateLabel)}</strong>：${esc(detail)}</li>`;
      }).join('');
      compareHtml = `
        <div class="occ-acc-compare" data-repaired="${cmp.repaired ? '1' : '0'}">
          <div class="occ-acc-compare-col occ-acc-before">
            <div class="occ-acc-compare-title">初版构建（已留存）</div>
            <div>状态：<strong>${cmp.initialAccepted ? '通过' : '❌ 拒收'}</strong></div>
            <div>外形：${esc(cmp.initialDims)} · SHA <code>${esc(cmp.initialStepSha)}</code></div>
            <div>实测偏差：${beforeTags}</div>
          </div>
          <div class="occ-acc-compare-arrow" aria-hidden="true">→</div>
          <div class="occ-acc-compare-col occ-acc-after">
            <div class="occ-acc-compare-title">第 ${esc(cmp.repairRounds)} 轮修模后复验</div>
            <div>状态：<strong>${cmp.finalAccepted ? '✅ 验收通过' : (summary.state === 'fail' ? '❌ 仍未通过' : '⚠️ 待复核')}</strong></div>
            <div>外形：${esc(cmp.finalDims)} · SHA <code>${esc(cmp.finalStepSha)}</code></div>
            <div>剩余偏差：${afterTags}</div>
          </div>
        </div>
        ${roundRows ? `<ul class="occ-acc-rounds">${roundRows}</ul>` : ''}
      `;
    }

    let failuresHtml = '';
    if (summary.failures.length) {
      const items = summary.failures.map((f) => {
        const delta = (f.delta_mm !== null && f.delta_mm !== undefined)
          ? ` <span class="occ-acc-delta">(偏差 ${esc(fmtNum(f.delta_mm, 3))} mm)</span>`
          : '';
        const hint = f.repair_hint
          ? `<div class="occ-acc-hint">→ 修正指引：${esc(f.repair_hint)}</div>`
          : '';
        return `
          <li class="occ-acc-fail-item">
            <div><strong>${esc(failureLabel(f.code))}</strong>${delta}：${esc(f.message)}</div>
            ${hint}
          </li>
        `;
      }).join('');
      failuresHtml = `<ul class="occ-acc-fail-list">${items}</ul>`;
    } else if (summary.state === 'fail' && summary.buildWarnings.length) {
      const items = summary.buildWarnings.map((w) => `<li class="occ-acc-fail-item">${esc(w)}</li>`).join('');
      failuresHtml = `<ul class="occ-acc-fail-list">${items}</ul>`;
    }

    let checksHtml = '';
    if (summary.checks.length) {
      const pills = summary.checks.map((c) => `<span class="occ-acc-ok-pill">✓ ${esc(c.detail || c.id)}</span>`).join('');
      checksHtml = `<div class="occ-acc-ok-list">${pills}</div>`;
    }

    let reviewHtml = '';
    if (summary.reviewItems.length) {
      const items = summary.reviewItems.map((note) => `<li>${esc(note)}</li>`).join('');
      reviewHtml = `
        <div class="occ-acc-review">
          <strong>需人工复核项（纯圆柱/平面 B-rep 测量未全覆盖）：</strong>
          <ul>${items}</ul>
        </div>
      `;
    }

    return `
      <div class="occ-acc-banner" data-state="${esc(summary.state)}">${esc(summary.badgeText)}</div>
      ${telemetryHtml}
      ${compareHtml}
      ${failuresHtml}
      ${checksHtml}
      ${reviewHtml}
    `;
  }

  return {
    esc,
    failureLabel,
    buildOccVerifyRequest,
    summarizeAcceptance,
    renderAcceptanceCardHtml,
  };
});
