(() => {
  const element = id => document.getElementById(id);
  const form = element('assemblyForm');
  const picker = element('assemblyTemplate');
  const fields = element('assemblyParameters');
  const preview = element('assemblyPreview');
  const download = element('assemblyDownload');
  const results = element('assemblyResults');
  const status = element('assemblyStatus');
  const reviewed = element('assemblyReviewed');
  const nextActions = element('assemblyNextActions');
  const parameterHint = element('assemblyParameterHint');
  const formatter = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 6, useGrouping: false});
  const number = value => formatter.format(value);
  let templates = [];
  let templateRequest;
  let template;
  let needsReview = false;
  let requestId = 0;
  let openingId = 0;
  let spec = null;

  function actionHint(text, step, complete = false) {
    window.workflowHint?.('assemblyActionHint', text);
    window.setWorkflowStep?.('assemblyWorkflow', step, complete);
  }

  function node(tag, text) {
    const item = document.createElement(tag);
    item.textContent = text;
    return item;
  }

  function invalidate() {
    requestId++;
    spec = null;
    download.disabled = true;
    if (nextActions) nextActions.hidden = true;
    results.hidden = true;
    const invalid = [...fields.querySelectorAll('input')].find(input => !input.validity.valid);
    const awaitingReview = needsReview && !reviewed.checked;
    preview.disabled = !template || awaitingReview || Boolean(invalid);
    const hint = !template ? '请先选择装配模板。'
      : awaitingReview ? '请勾选原文核对后再预检。'
      : invalid ? `请填妥「${template.parameters.find(parameter => parameter.id === invalid.name).label}」后再预检。`
      : '可运行预检。通过后才能下载规格 JSON。';
    actionHint(hint, template ? 1 : 0);
    status.textContent = needsReview && !reviewed.checked
      ? '部分描述需要核对。请检查原文和下方参数。'
      : '确认参数后运行预检。';
  }

  function select(id, draft) {
    template = templates.find(item => item.id === id);
    picker.value = template.id;
    if (parameterHint) parameterHint.textContent = template.id === 'cnc_feed_axis'
      ? '导轨与滑块高度、丝杠轴线和螺母座高度共同决定工作台能否闭合。行程与导程决定全程转数。'
      : template.id === 'cycloidal_reducer'
        ? '针齿数、分布圆、偏心距与让量共同决定摆线齿廓无根切与传动比；盘厚与净距决定中壳轴向净空。'
        : '请对照原图补齐尺寸。下列字段说明了参数关联的零件与配合，可在右侧检查结果。';
    needsReview = Boolean(draft?.review_required);
    reviewed.checked = false;
    element('assemblySource').hidden = !draft?.source_text;
    element('assemblyReview').hidden = !needsReview;
    element('assemblySourceText').textContent = draft?.source_text || '';
    fields.replaceChildren(...template.parameters.map(parameter => {
      const label = node('label', parameter.label);
      const input = document.createElement('input');
      input.type = 'number';
      input.required = parameter.default != null;
      input.step = 'any';
      input.name = parameter.id;
      input.value = draft?.parameters?.[parameter.id] ?? parameter.default ?? '';
      const row = node('span', '');
      row.className = 'asm-value';
      row.append(input, node('span', parameter.unit));
      const hint = node('small', parameter.affects);
      hint.id = 'asm-hint-' + parameter.id;
      input.setAttribute('aria-describedby', hint.id);
      label.append(row, hint);
      return label;
    }));
    invalidate();
  }

  async function open(draft) {
    openPanel('assemblyWorkbench');
    element('assemblyTitle').focus();
    const opening = ++openingId;
    if (template && !draft) return;
    if (!templates.length) {
      status.textContent = '正在读取装配模板…';
      try {
        templateRequest ??= fetch('/api/assembly-specs/templates').then(async response => {
          if (!response.ok) throw new Error('template request failed');
          return response.json();
        });
        templates = await templateRequest;
      } catch {
        templateRequest = undefined;
        status.textContent = '装配模板读取失败，请重新打开装配规格。';
        actionHint('暂时无法选择模板。重新打开本页后再试。', 0);
        return;
      }
      if (opening !== openingId) return;
      picker.replaceChildren(...templates.map(item => {
        const option = node('option', item.label);
        option.value = item.id;
        return option;
      }));
      picker.disabled = false;
    }
    select(draft?.template_id || templates[0].id, draft);
  }

  function render(data) {
    const groups = Object.fromEntries(data.groups.map(group => [group.id, group.label]));
    const count = data.groups.reduce((sum, group) => sum + group.instances.length, 0);
    element('assemblyInventory').textContent =
      `${data.bom.length} 种零件 · ${count} 个实例 · ${data.groups.length} 个装配组`;
    element('assemblyBom').replaceChildren(...data.bom.map(part => {
      const row = document.createElement('tr');
      const groupCounts = Object.entries(part.quantities_by_group)
        .map(([id, count]) => `${groups[id]} × ${count}`).join('，');
      row.append(node('td', part.label), node('td', part.quantity), node('td', groupCounts));
      return row;
    }));
    element('assemblyChecks').replaceChildren(...data.checks.map(check => {
      const item = node('li', '');
      item.className = check.passed ? 'asm-pass' : 'asm-fail';
      item.append(node('strong', `${check.passed ? '通过' : '未通过'} · ${check.label}`),
        node('span', check.detail));
      return item;
    }));
    spec = data.spec;
    const tasks = spec?.verification_tasks || data.verification_plan || [];
    element('assemblyVerification').hidden = !tasks.length;
    if (tasks.length) {
      const {stroke_mm, full_stroke_turns, crank_offset_mm, reduction_ratio,
        output_angle_per_input_rev_deg, short_width_ratio_k1, disc_motion_hole_d_mm} = data.derived || {};
      element('assemblyDerived').textContent = reduction_ratio != null
        ? `传动比 ${number(reduction_ratio)}:1 · 输入 +360° 输出 ${number(output_angle_per_input_rev_deg)}° · 短幅系数 K1=${number(short_width_ratio_k1)} · 运动孔 Ø${number(disc_motion_hole_d_mm)} mm`
        : crank_offset_mm != null ? `图纸偏心距 ${number(crank_offset_mm)} mm`
        : stroke_mm == null ? '' : `行程 ${number(stroke_mm)} mm · 全行程转数 ${number(full_stroke_turns)} 圈`;
      const mates = spec?.mates || data.mates_plan || [];
      const mateDetails = element('assemblyMates').closest('details');
      if (mateDetails) {
        mateDetails.hidden = !mates.length;
        const summary = mateDetails.querySelector('summary');
        if (summary) summary.textContent = `配合（${mates.length}）`;
      }
      element('assemblyMates').replaceChildren(...mates.map(mate => node('li', mate.label)));
      element('assemblyTasks').replaceChildren(...tasks.map(task => {
        let detail = '';
        if (task.type === 'driven_motion') {
          detail = `（Z ${number(task.follower.start_z_mm)} → ${number(task.follower.target_z_mm)} mm，` +
            `丝杠转角 ${number(task.driver.target_angle_deg)}°）`;
        }
        return node('li', task.label + detail);
      }));
    }
    download.disabled = !spec;
    if (nextActions) nextActions.hidden = !spec;
    actionHint(spec ? '规格已就绪，可下载 JSON。' : '预检未通过，下载暂不可用。调整右侧标出的项目后重试。', spec ? 2 : 1);
    results.hidden = false;
    status.textContent = !spec
      ? '预检未通过，请检查标出的参数。'
      : spec.geometry_source.binding === 'nominal_reference'
        ? '预检通过，规格可下载。装配与运动任务待原生执行。'
        : '预检通过，规格可下载。变型需重新绑定几何并执行原生验收。';
  }

  picker.addEventListener('change', () => select(picker.value));
  fields.addEventListener('input', invalidate);
  reviewed.addEventListener('change', invalidate);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (preview.disabled) return;
    invalidate();
    const request = requestId;
    preview.disabled = true;
    status.textContent = '预检中…';
    actionHint('预检正在运行，结果返回后可继续。', 1);
    const parameters = Object.fromEntries([...fields.querySelectorAll('input')]
      .filter(input => input.value !== '')
      .map(input => [input.name, input.valueAsNumber]));
    try {
      const response = await post('/api/assembly-specs/preview', {template_id: template.id, parameters});
      if (request !== requestId) return;
      if (response.status === 200) render(response.data);
      else {
        status.textContent = typeof response.data.detail === 'string' ? response.data.detail : '装配预检请求失败。';
        actionHint('请根据预检消息调整参数后重试。', 1);
      }
    } catch {
      if (request === requestId) {
        status.textContent = '装配预检连接失败。';
        actionHint('请检查本机 Web 服务后重试预检。', 1);
      }
    } finally {
      if (request === requestId) preview.disabled = false;
    }
  });
  download.addEventListener('click', () => {
    if (!spec) return;
    const file = new Blob([JSON.stringify(spec, null, 2) + '\n'], {type: 'application/json'});
    const url = URL.createObjectURL(file);
    const link = document.createElement('a');
    link.href = url;
    link.download = spec.template.id + '-assembly-spec.json';
    link.click();
    actionHint('已请求下载规格 JSON，可用其核对 BOM 与配合。', 2, true);
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  element('assemblyOpenWorkshop')?.addEventListener('click', () => window.wholeAssembly.resume());
  element('assemblyOpenNativeTemplate')?.addEventListener('click', () => {
    window.workbenchTasks.newText();
    if (!element('workbench').hidden) document.querySelector('[data-example="sleeve_shaft"]')?.click();
  });
  window.assemblyWorkbench = {open};
})();
