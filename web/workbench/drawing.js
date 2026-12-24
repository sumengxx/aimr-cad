(() => {
  const drawing = $('drawingFile');
  const reference = $('drawingReference');
  const consent = $('drawingConsent');
  const readButton = $('drawingRead');
  const uploadForm = $('drawingUploadForm');
  const readForm = $('drawingReadForm');
  const readStatus = $('drawingReadStatus');
  const review = $('drawingReviewForm');
  const dimensions = $('drawingDimensions');
  const reviewed = $('drawingReviewed');
  const confirm = $('drawingConfirm');
  const trial = $('drawingTrial');
  const partNumber = $('drawingPartNumber');
  const pageChoices = $('drawingPageChoices');
  const timeoutSelect = $('drawingTimeout');
  const cropSummary = $('drawingCropSummary');
  const cropClear = $('drawingCropClear');
  const reviewStatus = $('drawingReviewStatus');
  const localText = $('drawingLocalTextOutput');
  const vectorSummary = $('drawingVectorSummary');
  const manualForm = $('drawingManualForm');
  const manualFile = $('drawingManualFile');
  const manualCheck = $('drawingManualReviewed');
  const manualSubmit = $('drawingManualSubmit');
  const manualStatus = $('drawingManualStatus');
  const headers = {'X-AIMR-Drawing': '1'};
  const endpoint = '/api/workbench/drawing-reads/';
  let result;
  let saved;
  let crop = null;
  let loading = 0;
  let busy = false;
  let confirming = false;
  let manualJson = '';

  function syncCropUI() {
    if (!cropSummary || !cropClear) return;
    if (crop) {
      cropSummary.textContent = `已框选第 ${crop.page} 页局部区域（${Math.round(crop.w * 100)}% × ${Math.round(crop.h * 100)}%）`;
      cropClear.hidden = false;
    } else {
      cropSummary.textContent = '未框选时发送整页。可在原图预览点「框选裁切」，只发送目标零件区域。';
      cropClear.hidden = true;
    }
  }

  function filePayload(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onerror = () => reject(new Error('无法读取本地文件。'));
      reader.onload = () => resolve({name: file.name, content: reader.result.split(',', 2)[1]});
      reader.readAsDataURL(file);
    });
  }

  function element(tag, text) {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
  }

  function updateConfirm() {
    confirm.disabled = busy || confirming || !result?.family || result.blockers.length > 0 || !reviewed.checked ||
      (Boolean(result?.geometry_limitation) && !trial.checked) ||
      [...dimensions.querySelectorAll('input')].some(input => !input.value || !input.validity.valid);
  }

  function resetReview() {
    localText.hidden = true;
    result = null;
    review.hidden = true;
    reviewed.checked = false;
    trial.checked = false;
    reviewStatus.textContent = '';
    updateConfirm();
  }

  function showReview(data) {
    resetReview();
    result = data;
    $('drawingTrialLimit').textContent = data.geometry_limitation || '';
    $('drawingTrialCheck').hidden = !data.geometry_limitation;
    $('drawingResultTitle').textContent = data.family ? '核对' + data.label + '尺寸' : '读图待复核';
    $('drawingSources').textContent = data.drawing + (data.reference
      ? ' · ' + data.reference + (data.reference_kind === 'cad_reference' ? '（本机留档）' : '（已参与对照）')
      : '');
    const annotations = data.annotations ?? [];
    $('drawingAnnotationTable').hidden = !annotations.length;
    $('drawingAnnotationSummary').textContent = annotations.length
      ? `已转录 ${annotations.length} 条，请对照原图复核。`
      : data.annotations ? '本次未提取到可复核的原始标注。' : '这份旧记录需重新读图才能提取原始标注。';
    $('drawingAnnotationRows').replaceChildren(...annotations.map(({label, mark, page, view}) => {
      const row = document.createElement('tr');
      row.append(element('td', label), element('td', mark), element('td', `第 ${page} 页 · ${view}`));
      return row;
    }));
    const blockers = $('drawingBlockers');
    blockers.replaceChildren(...data.blockers.map(text => element('li', text)));
    blockers.hidden = !data.blockers.length;
    $('drawingReviewCheck').hidden = !data.family || Boolean(data.blockers.length);
    confirm.hidden = !data.family;
    const hasTemplate = Boolean(data.family);
    window.workflowHint?.('drawingNextHint', hasTemplate
      ? (data.blockers.length ? '请先处理上方待复核项，再重新读图或导入人工核图方案。'
        : '按原图核对下列尺寸，勾选确认后进入生成与验收页面。')
      : (annotations.length ? '原始尺寸标注已列出。' : '请先核对原图上的尺寸。') +
        ' 可用这些尺寸编辑自由特征树，或导入人工核图方案继续。');
    const handoff = $('drawingToFeatureBuilder');
    const handoffAI = $('drawingToFeatureBuilderAI');
    if (handoff) {
      handoff.hidden = hasTemplate && !annotations.length;
      if (handoffAI) handoffAI.hidden = handoff.hidden || !annotations.length;
      $('drawingReviewManual').hidden = hasTemplate && !data.blockers.length;
      $('drawingFreeActions').hidden = handoff.hidden && $('drawingReviewManual').hidden;
    } else if ($('drawingFreeActions')) $('drawingFreeActions').hidden = hasTemplate && !data.blockers.length;
    dimensions.replaceChildren(...data.dimensions.map(({id, label, evidence}) => {
      const wrapper = element('label', label);
      const input = document.createElement('input');
      input.name = id;
      input.type = 'number';
      input.min = '0.01';
      input.max = '10000';
      input.step = 'any';
      input.required = true;
      input.value = evidence?.value ?? '';
      const row = element('span', '');
      row.className = 'asm-value';
      row.append(input);
      if (data.unit === 'mm' || data.unit === undefined && !data.blockers.includes('图纸毫米单位未确认。')) {
        row.append(element('span', 'mm'));
      }
      const source = evidence ? `第 ${evidence.page} 页 · ${evidence.view} · ${evidence.mark}` : '待按原图补充';
      wrapper.append(row, element('small', source));
      return wrapper;
    }));
    review.hidden = false;
    updateConfirm();
  }

  function reset() {
    if (busy || confirming) return;
    loading++;
    saved = undefined;
    crop = null;
    syncCropUI();
    uploadForm.reset();
    uploadForm.hidden = false;
    readForm.hidden = true;
    $('drawingManual').hidden = true;
    $('drawingManual').open = false;
    if ($('drawingTools')) $('drawingTools').open = false;
    manualForm.reset();
    manualJson = '';
    manualSubmit.disabled = true;
    $('drawingManualSummary').textContent = '';
    manualStatus.textContent = '';
    const preview = $('drawingIntakePreview');
    preview.hidden = true;
    preview.replaceChildren();
    delete preview.dataset.readId;
    $('drawingTitle').textContent = '按图重建';
    workbenchTasks.steps($('drawingIntakeSteps'), 0);
    resetReview();
    consent.checked = false;
    readStatus.textContent = '';
  }

  function showSaved(record) {
    saved = record;
    uploadForm.hidden = true;
    readForm.hidden = false;
    $('drawingLocalText').hidden = !/\.(pdf|dxf)$/i.test(record.drawing);
    if (vectorSummary) {
      const label = record.vector_summary?.is_vector_drawing ? vectorSummaryLabel(record.vector_summary) : '';
      vectorSummary.textContent = label;
      vectorSummary.hidden = !label;
    }
    $('drawingManual').hidden = false;
    $('drawingIntakePreview').hidden = false;
    $('drawingTitle').textContent = record.drawing;
    $('drawingSavedFiles').textContent = [record.drawing, record.reference].filter(Boolean).join(' · ');
    partNumber.value = record.scope?.part_number || '';
    partNumber.required = record.pages > 3;
    const selected = record.scope?.pages ?? (record.pages <= 3 ? Array.from({length:record.pages}, (_, i) => i + 1) : []);
    pageChoices.replaceChildren(...Array.from({length:record.pages}, (_, i) => {
      const label = element('label', '');
      const input = document.createElement('input');
      input.type = 'checkbox';
      input.value = i + 1;
      input.checked = selected.includes(i + 1);
      label.append(input, String(i + 1));
      return label;
    }));
    readButton.textContent = ['read_failed', 'review'].includes(record.status) ? '重新读图' : '开始读图';
    crop = record.scope?.crop || null;
    syncCropUI();
    workbenchTasks.sourcePreview($('drawingIntakePreview'), record, {
      allowCrop: true,
      onCropChange(nextCrop) {
        crop = nextCrop;
        syncCropUI();
        resetReview();
        if (crop) {
          const box = [...pageChoices.querySelectorAll('input')].find(el => Number(el.value) === crop.page);
          const checkedCount = pageChoices.querySelectorAll('input:checked').length;
          if (box && !box.checked) {
            if (checkedCount < 3) box.checked = true;
            else readStatus.textContent = `第 ${crop.page} 页未在当前勾选页内，请先取消其他页再勾选第 ${crop.page} 页。`;
          }
        }
      },
    });
    workbenchTasks.steps($('drawingIntakeSteps'), 1, record.status === 'read_failed');
    if (!$('drawingWorkbench').hidden) workbenchTasks.setLocation('drawing=' + record.read_id);
    if (record.analysis && (!record.scope || JSON.stringify(record.analysis.scope) === JSON.stringify(record.scope))) {
      showReview({...record.analysis, read_id: record.read_id});
    }
    readStatus.textContent = {
      uploaded: '资料已保存在本机。',
      reading: '正在读图，可稍后重新打开此任务查看结果。',
      read_failed: record.error || '上一轮读图中断，可以使用已保存的资料重试。',
      review: '请对照原图核对尺寸。',
    }[record.status];
  }

  function message(response, fallback) {
    return typeof response.data.detail === 'string' ? response.data.detail : fallback;
  }

  $('drawingLocalText').addEventListener('click', async event => {
    if (!saved || busy || confirming) return;
    const id = saved.read_id;
    const pages = [...pageChoices.querySelectorAll('input:checked')].map(input => Number(input.value));
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const r = await post(endpoint + id + '/local-text', {pages, part_number: partNumber.value.trim(), crop}, headers);
      if (saved?.read_id !== id) return;
      localText.hidden = false;
      if (r.status === 200) {
        const transcript = r.data.pages.map(({page, text, truncated}) =>
          `第 ${page} 页\n${text || '此区域没有可提取的文字，请对照原图核对。'}${truncated ? '\n（文字已截断）' : ''}`);
        const vectors = r.data.vector_offline_plan;
        localText.textContent = [r.data.vector_ir_summary, vectors?.reason,
          ...(vectors?.missing_dimensions || []), ...(vectors?.conflicts || []), ...transcript].filter(Boolean).join('\n\n');
      } else {
        localText.textContent = message(r, '本机图纸文字提取失败。');
      }
    } catch {
      if (saved?.read_id === id) {
        localText.textContent = '无法连接本地工作台。';
        localText.hidden = false;
      }
    } finally {
      button.disabled = false;
    }
  });

  manualFile.addEventListener('change', async () => {
    const file = manualFile.files[0];
    const summary = $('drawingManualSummary');
    manualJson = '';
    manualCheck.checked = false;
    manualSubmit.disabled = true;
    summary.textContent = '';
    manualStatus.textContent = '';
    if (!file) return;
    try {
      if (file.size > 256 * 1024) throw new Error('人工核图方案最大 256 KB。');
      const raw = (await file.text()).replace(/^\uFEFF/, '');
      if (manualFile.files[0] !== file) return;
      const plan = JSON.parse(raw);
      if (!plan?.part_number || !Array.isArray(plan.pages) || !Array.isArray(plan.checks)) {
        throw new Error('方案缺少零件编号、原图页码或检查项。');
      }
      summary.textContent = [plan.part_number, `原图页 ${plan.pages.join('、')}`, `${plan.checks.length} 项实测`, plan.limitation].filter(Boolean).join(' · ');
      manualJson = raw;
      manualSubmit.disabled = !manualCheck.checked;
    } catch (error) {
      if (manualFile.files[0] === file) manualStatus.textContent = error.message;
    }
  });

  manualCheck.addEventListener('change', () => {
    manualSubmit.disabled = !manualJson || !manualCheck.checked || confirming;
  });

  manualForm.addEventListener('submit', async event => {
    event.preventDefault();
    if (!saved || !manualJson || !manualCheck.checked || busy || confirming) return;
    confirming = true;
    manualSubmit.disabled = manualFile.disabled = manualCheck.disabled = true;
    updateConfirm();
    manualStatus.textContent = '正在校验原图、方案和实测检查…';
    try {
      const response = await fetch(endpoint + saved.read_id + '/manual-plan', {
        method: 'POST', headers: {...headers, 'Content-Type': 'application/json'},
        body: '{"reviewed":true,"plan":' + manualJson + '}',
      });
      const data = await response.json();
      if (!response.ok) {
        manualStatus.textContent = message({data}, '核图方案校验失败。');
        return;
      }
      manualStatus.textContent = '人工核图方案已确认。';
      await workbenchTasks.openTask(data.task_id);
    } catch {
      manualStatus.textContent = '无法连接本地工作台，可从最近任务继续。';
    } finally {
      confirming = false;
      manualSubmit.disabled = manualFile.disabled = manualCheck.disabled = false;
      updateConfirm();
    }
  });

  for (const id of ['drawingOpenManual', 'drawingReviewManual']) {
    $(id)?.addEventListener('click', () => {
      $('drawingManual').open = true;
      manualFile.focus();
    });
  }
  function sendDrawingToWorkshop(autoGenerate) {
    if (!result || !window.featureBuilder?.drawingPrompt) return;
    const prompt = window.featureBuilder.drawingPrompt(result, {
      scope: saved?.scope, drawing: saved?.drawing, partNumber: partNumber.value.trim(),
    });
    const hint = autoGenerate
      ? '已带入原图对照与读取的标注摘要，正在让 AI 生成 Schema v2 特征树草稿。生成后请对照右侧原图核对每一项尺寸再建模。'
      : (result.annotations?.length
        ? '已带入原图对照与读取的标注摘要。请核对后点击「全新生成特征树」，或按原图用特征积木组装。未标注尺寸请先复核。'
        : '已带入原图对照与读图范围。请先核对原图并补充尺寸，再生成或组装特征。');
    openFeatureWorkshop(prompt, hint, {autoGenerate, sourceRecord: saved});
  }
  $('drawingToFeatureBuilder')?.addEventListener('click', () => sendDrawingToWorkshop(false));
  $('drawingToFeatureBuilderAI')?.addEventListener('click', () => sendDrawingToWorkshop(true));
  if (!$('workbenchAIDialog')) {
    $('drawingConfigureAI').onclick = () => {
      openPanel('workbench');
      $('drawingSettingsReturn').hidden = false;
      $('modelSettings').hidden = false;
      $('modelSettings').open = true;
      $('partProvider').focus();
    };
    $('drawingSettingsReturn').onclick = () => openPanel('drawingWorkbench');
  }
  $('drawingCatalog').onclick = () => {
    if (saved) wholeAssembly.open(saved.read_id);
  };

  uploadForm.addEventListener('dragover', event => event.preventDefault());
  uploadForm.addEventListener('drop', event => {
    event.preventDefault();
    const files = event.dataTransfer?.files;
    if (busy || !files?.length) return;
    if (files.length !== 1 || !/\.(dxf|pdf|png|jpe?g)$/i.test(files[0].name)) {
      readStatus.textContent = '请拖放一张 DXF、PDF、PNG 或 JPEG 工程图。';
      return;
    }
    drawing.files = files;
    readStatus.textContent = '原图已选中，点击「保存资料」继续。';
  });
  uploadForm.addEventListener('submit', async event => {
    event.preventDefault();
    const file = drawing.files[0];
    const secondary = reference.files[0];
    if (!file || busy) return;
    if (file.size > 8 * 1024 * 1024 || (secondary && secondary.size > 12 * 1024 * 1024)) {
      readStatus.textContent = '请按页面标明的大小限制上传。';
      return;
    }
    busy = true;
    $('drawingUpload').disabled = true;
    readStatus.textContent = '正在保存原图和参考资料…';
    try {
      const payload = {drawing: await filePayload(file)};
      if (secondary) payload.reference = await filePayload(secondary);
      const response = await post(endpoint + 'prepare', payload, headers);
      if (response.status !== 200) {
        readStatus.textContent = message(response, '保存资料失败。');
        return;
      }
      uploadForm.reset();
      showSaved(await workbenchTasks.load(endpoint + response.data.read_id));
    } catch {
      readStatus.textContent = '本地服务连接失败。若资料已保存，可以从「最近任务」继续。';
    } finally {
      busy = false;
      $('drawingUpload').disabled = false;
      updateConfirm();
    }
  });

  readForm.addEventListener('submit', async event => {
    event.preventDefault();
    if (!saved || !consent.checked || busy || confirming) return;
    const pages = [...pageChoices.querySelectorAll('input:checked')].map(input => Number(input.value));
    if (!pages.length || pages.length > 3) {
      readStatus.textContent = '请勾选 1 至 3 个原图页码。';
      return;
    }
    busy = true;
    updateConfirm();
    consent.disabled = readButton.disabled = partNumber.disabled = true;
    if (timeoutSelect) timeoutSelect.disabled = true;
    if (cropClear) cropClear.disabled = true;
    for (const input of pageChoices.querySelectorAll('input')) input.disabled = true;
    const timeoutS = Number(timeoutSelect?.value || 120);
    readStatus.textContent = crop
      ? `正在读取第 ${crop.page} 页框选区域（超时上限 ${timeoutS} 秒）…`
      : `正在读取图纸（超时上限 ${timeoutS} 秒）…`;
    try {
      const payload = {consent: true, pages, part_number: partNumber.value.trim(), timeout_s: timeoutS};
      if (crop && pages.includes(crop.page)) payload.crop = crop;
      const aiHeaders = await workbenchAI.headers(payload);
      if (!payload.provider) {
        readStatus.textContent = '请先配置支持图片输入的 AI 模型。';
        return;
      }
      const response = await post(endpoint + saved.read_id + '/read', payload, {...aiHeaders, ...headers});
      if (response.status !== 200) {
        workbenchTasks.steps($('drawingIntakeSteps'), 1, true);
        const next = response.status === 422 ? '已保留资料，可调整范围后重试。' : '已保留资料，可从当前任务重试。';
        readStatus.textContent = message(response, '读图请求失败。') + ' ' + next;
        readButton.textContent = '重新读图';
        return;
      }
      workbenchTasks.steps($('drawingIntakeSteps'), 1);
      showReview(response.data);
      readButton.textContent = '重新读图';
      readStatus.textContent = response.data.blockers.length ? '读图完成，有待处理项。' : '读图完成，请核对原图。';
    } catch {
      readStatus.textContent = '本地服务连接失败，已保存的资料可用于重试。';
    } finally {
      busy = false;
      consent.disabled = readButton.disabled = partNumber.disabled = false;
      if (timeoutSelect) timeoutSelect.disabled = false;
      if (cropClear) cropClear.disabled = false;
      for (const input of pageChoices.querySelectorAll('input')) input.disabled = false;
      updateConfirm();
    }
  });
  reviewed.addEventListener('change', updateConfirm);
  trial.addEventListener('change', updateConfirm);
  if (cropClear) cropClear.addEventListener('click', () => {
    crop = null;
    syncCropUI();
    resetReview();
    $('drawingIntakePreview')._setCrop?.(null, false);
  });
  partNumber.addEventListener('input', () => {
    resetReview();
    readStatus.textContent = '';
  });
  pageChoices.addEventListener('change', () => {
    resetReview();
    const checked = [...pageChoices.querySelectorAll('input:checked')].map(input => Number(input.value));
    if (crop && !checked.includes(crop.page)) {
      crop = null;
      syncCropUI();
      $('drawingIntakePreview')._setCrop?.(null, false);
    }
    readStatus.textContent = '';
  });
  dimensions.addEventListener('input', () => {
    reviewed.checked = false;
    updateConfirm();
  });
  review.addEventListener('submit', async event => {
    event.preventDefault();
    if (confirm.disabled) return;
    if (flangePending || ['queued', 'running'].includes(flangeTask?.status)) {
      reviewStatus.textContent = '请等当前建模任务结束后再确认这张图纸。';
      return;
    }
    const fields = [...dimensions.querySelectorAll('input')];
    const parameters = Object.fromEntries(fields.map(input => [input.name, input.valueAsNumber]));
    confirming = true;
    updateConfirm();
    const controls = [...fields, ...pageChoices.querySelectorAll('input'), partNumber, trial, consent, readButton, reviewed];
    for (const control of controls) control.disabled = true;
    reviewStatus.textContent = '正在校验尺寸并提交确认…';
    try {
      const response = await post('/api/workbench/drawing-reads/' + result.read_id + '/confirm',
        {parameters, reviewed: true, trial: trial.checked}, headers);
      if (response.status !== 200) {
        reviewStatus.textContent = typeof response.data.detail === 'string'
          ? response.data.detail : '确认失败。';
        return;
      }
      reviewStatus.textContent = '图纸方案已确认，可生成原生零件。';
      if (!$('drawingWorkbench').hidden) {
        adoptWorkbenchTask(response.data);
        openPanel('workbench');
        $('workbenchTitle').focus();
      }
    } catch {
      reviewStatus.textContent = '确认失败，无法连接本地工作台。';
    } finally {
      for (const control of controls) control.disabled = false;
      confirming = false;
      updateConfirm();
    }
  });

  window.drawingIntake = {
    reset,
    get id() { return saved?.read_id; },
    async load(id, scope) {
      if (busy || confirming) return;
      reset();
      const request = ++loading;
      readStatus.textContent = '正在恢复图纸任务…';
      try {
        const record = await workbenchTasks.load(endpoint + id);
        if (request !== loading || $('drawingWorkbench').hidden) return;
        if (record.task_id) {
          await workbenchTasks.openTask(record.task_id);
          return;
        }
        showSaved(record);
        if (scope) {
          partNumber.value = scope.lookup;
          const pages = [scope.page, ...scope.pages.filter(page => page !== scope.page)].slice(0, 3);
          for (const input of pageChoices.querySelectorAll('input')) input.checked = pages.includes(Number(input.value));
        }
      } catch (error) {
        if (request === loading) readStatus.textContent = error.message;
      }
    },
    async open() {
      $('drawingTitle').focus();
      if (!saved) workbenchTasks.steps($('drawingIntakeSteps'), 0);
      const selection = {};
      await workbenchAI.headers(selection);
      const option = $('partProvider').selectedOptions[0];
      const label = selection.provider ? option.textContent + ' · ' + selection.model
        : '请选择支持图片输入的服务和模型';
      $('drawingProvider').textContent = label;
      consent.checked = false;
    },
  };
})();
