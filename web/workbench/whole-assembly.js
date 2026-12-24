(() => {
  const headers = {'X-AIMR-Drawing': '1'};
  const drawingUrl = '/api/workbench/drawing-reads/';
  const catalogsUrl = '/api/workbench/catalogs';
  const jobUrl = '/api/workbench/whole-assemblies/';
  const status = $('wholeMessage');
  const ROLE_LABELS = {subassembly: '子装', detail_part: '详图', standard_part: '标准件', custom_part: '定制件'};
  let catalog, job, customMode = false, request = 0, listRequest = 0, poll;
  let draftStarted = false;
  let runningRequest;
  let importId = 0;
  let planReading = false;
  let importError = '';
  let editorRevision = 0;
  let sourcesRequest;
  let cachedSources = {tasks: [], native_parts: []};
  let stagedBuiltParts = [];
  let viewsObjectUrl = null;
  let viewsJobId = null;
  let motionJobId = null;
  let linkedSourceReadId = null;
  const sourceError = '暂时无法读取可用零件，已有绑定可继续查看。请刷新可用零件后重试。';
  const editor = $('wholeAssemblyEditor') && window.assemblyBuilder?.mount(document, editorChanged);

  function clearWholeViews() {
    if (viewsObjectUrl) {
      URL.revokeObjectURL(viewsObjectUrl);
      viewsObjectUrl = null;
    }
    viewsJobId = null;
    const card = $('wholeViewsCard');
    const img = $('wholeViewsImg');
    const link = $('wholeViewsLink');
    if (card) card.hidden = true;
    if (img) img.removeAttribute('src');
    if (link) link.removeAttribute('href');
  }

  function clearWholeMotion() {
    motionJobId = null;
    const card = $('wholeMotionCard');
    const summary = $('wholeMotionSummary');
    const rows = $('wholeMotionRows');
    if (card) card.hidden = true;
    if (summary) summary.textContent = '';
    if (rows) rows.replaceChildren();
  }

  function formatMotionRot(value) {
    const num = Number(value ?? 0);
    if (!Number.isFinite(num) || Math.abs(num) < 1e-9) return '0';
    return num < 1e-3 ? num.toExponential(2) : num.toFixed(5);
  }

  function renderMotionSamples(samples, expectedCount) {
    const card = $('wholeMotionCard');
    const summary = $('wholeMotionSummary');
    const rows = $('wholeMotionRows');
    if (!card || !rows || !Array.isArray(samples) || !samples.length) {
      clearWholeMotion();
      return;
    }
    let maxPos = 0;
    let totalMateErr = 0;
    let totalInf = 0;
    const trs = samples.map(sample => {
      const tr = node('tr', '');
      const posErr = Number(sample?.max_position_error_mm ?? 0);
      const rotErr = Number(sample?.max_rotation_matrix_error ?? sample?.max_pose_error ?? 0);
      const mateErr = Number(sample?.mate_errors ?? 0);
      const inf = sample?.interference;
      const newCross = Number(inf?.new_cross_count ?? 0);
      const intra = Number(inf?.intra_group_count ?? 0);
      const vol = Number(inf?.total_new_cross_volume_mm3 ?? 0);
      if (Number.isFinite(posErr) && posErr > maxPos) maxPos = posErr;
      if (Number.isFinite(mateErr)) totalMateErr += mateErr;
      if (inf) totalInf += newCross + intra;
      const infText = !inf
        ? '未检'
        : newCross === 0 && intra === 0
          ? '0 处（无干涉）'
          : `${newCross} 跨件 / ${intra} 组内（${vol.toFixed(3)} mm³）`;
      tr.append(
        node('td', String(sample?.label || '姿态')),
        node('td', String(sample?.driver || '—')),
        node('td', `${posErr.toFixed(4)} mm`),
        node('td', formatMotionRot(rotErr)),
        node('td', String(mateErr)),
        node('td', infText),
      );
      return tr;
    });
    rows.replaceChildren(...trs);
    if (summary) {
      const total = expectedCount || samples.length;
      summary.textContent = `${samples.length}/${total} 姿态通过 · 最大位置误差 ${maxPos.toFixed(4)} mm · ${totalMateErr} 配合错误 · ${totalInf} 处干涉`;
    }
    card.hidden = false;
  }

  function asciiAssemblyFileName(rawName, index, used) {
    const base = String(rawName || '').replace(/\.sldprt$/i, '');
    let stem = base.replace(/[^A-Za-z0-9_.-]+/g, '_').replace(/^[^A-Za-z0-9_]+/, '')
      .replace(/_+/g, '_').replace(/[._-]+$/, '').slice(0, 48);
    if (!stem || /^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)/i.test(stem)) {
      stem = `Part_${String(index + 1).padStart(2, '0')}`;
    }
    let candidate = `${stem}.sldprt`;
    let seq = 2;
    while (used.has(candidate.toLowerCase())) {
      candidate = `${stem.slice(0, 42)}_${seq++}.sldprt`;
    }
    used.add(candidate.toLowerCase());
    return candidate;
  }

  function notifyStagedParts() {
    document.dispatchEvent(new CustomEvent('workbench-assembly-staged', {
      detail: {count: stagedBuiltParts.length, items: stagedBuiltParts.map(item => ({...item}))},
    }));
  }

  function addBuiltPart(item) {
    if (!item || !item.path || !item.sha256) return {added: false, count: stagedBuiltParts.length};
    const existingIdx = stagedBuiltParts.findIndex(row => row.path === item.path);
    const rawQty = Math.round(Number(item.quantity));
    const quantity = Number.isFinite(rawQty) && rawQty >= 1 && rawQty <= 96 ? rawQty : 1;
    const entry = {
      path: String(item.path),
      sha256: String(item.sha256),
      file: String(item.file || item.path.split('/').pop() || 'part.sldprt'),
      name: String(item.name || item.file || '自由零件'),
      number: String(item.number || '').trim().slice(0, 32),
      quantity,
      dims_mm: Array.isArray(item.dims_mm) ? [...item.dims_mm] : [],
    };
    let added = false;
    if (existingIdx >= 0) {
      stagedBuiltParts[existingIdx] = entry;
    } else {
      stagedBuiltParts.push(entry);
      added = true;
    }
    notifyStagedParts();
    return {added, updated: !added, count: stagedBuiltParts.length};
  }

  function editorChanged() {
    editorRevision++;
    importError = '';
    $('wholeReviewed').checked = false;
    if (job?.status === 'confirmed') {
      job = undefined;
      $('wholeResult').hidden = true;
      clearWholeViews();
      clearWholeMotion();
      if (catalog) workbenchTasks.setLocation('catalog=' + catalog.read_id);
    }
    if ($('wholeExportPlan')) {
      try { editor.read(); $('wholeExportPlan').disabled = false; }
      catch { $('wholeExportPlan').disabled = true; }
    }
    syncProgress();
  }

  async function refreshSources() {
    if (!editor) return false;
    if (!sourcesRequest) {
      sourcesRequest = workbenchTasks.load('/api/workbench/assembly-sources')
        .then(result => {
          cachedSources = result || {tasks: [], native_parts: []};
          editor.setSources(cachedSources);
          if (status.textContent === sourceError) status.textContent = '';
          return true;
        })
        .catch(() => {
          status.textContent = sourceError;
          return false;
        })
        .finally(() => { sourcesRequest = undefined; });
    }
    return sourcesRequest;
  }
  editor?.setSourceLoader(refreshSources);

  function syncSpatialButtons() {
    const geomBtn = $('wholeAutoLayoutGeom');
    const visBtn = $('wholeAutoLayoutVision');
    const loaded = Boolean(editor?.loaded);
    const hasDrawing = Boolean(catalog?.read_id || linkedSourceReadId);
    if (geomBtn) geomBtn.disabled = !loaded;
    if (visBtn) {
      visBtn.hidden = !hasDrawing;
      visBtn.disabled = !loaded || !hasDrawing;
    }
  }

  function syncProgress() {
    const step = job ? 3 : editor?.loaded || draftStarted || $('wholePlanFile').files.length ? 2 : catalog?.parts.length ? 1 : 0;
    window.setWorkflowStep?.('wholeWorkflow', step, job?.status === 'accepted');
    const canRun = job?.status === 'confirmed';
    const blocked = window.workbenchEnvironment?.nativeBlock;
    $('wholeRun').disabled = Boolean(!canRun || runningRequest === job.id || blocked);
    const hint = $('wholeRunHint');
    if (hint) hint.hidden = !canRun;
    window.workflowHint?.('wholeRunHint', !canRun ? '' : runningRequest === job.id ? '正在提交原生任务…'
      : blocked || '方案已确认。生成后可查看总装与核验结果。');
    syncSpatialButtons();
  }

  function node(tag, value) {
    const element = document.createElement(tag);
    element.textContent = value;
    return element;
  }

  function setView() {
    openPanel('wholeWorkbench');
    $('wholeTitle').focus();
  }

  async function submit(url, data, moreHeaders) {
    const response = await post(url, data, {...headers, ...moreHeaders});
    if (response.status !== 200) throw new Error(typeof response.data.detail === 'string'
      ? response.data.detail : '本机工作台请求失败。');
    return response.data;
  }

  function renderCatalog(data) {
    catalog = data;
    $('wholeContent').hidden = false;
    $('wholeSource').textContent = `${data.drawing} · ${data.pages} 页`;
    const bomCount = data.parts.filter(row => row.kind === 'bom').length;
    const subCount = data.parts.filter(row => row.role === 'subassembly').length;
    const stdCount = data.parts.filter(row => row.role === 'standard_part').length;
    const detailCount = data.parts.length - bomCount;
    const note = bomCount
      ? `识别到 ${bomCount} 条明细（含 ${subCount} 个子装、${stdCount} 项标准件）和 ${detailCount} 个详图编号，请核对原图。`
      : '当前未识别到可核对的明细。扫描件可选页进行视觉补录。';
    $('wholeCatalogNotes').textContent = [note, ...data.notes].join(' ');
    $('wholeCatalogRows').replaceChildren(...data.parts.map(row => {
      const tr = node('tr', '');
      tr.dataset.number = row.number;
      const name = node('td', row.label);
      const roleTag = ROLE_LABELS[row.role];
      if (roleTag) {
        const badge = node('span', roleTag);
        badge.className = 'whole-role-tag';
        badge.dataset.role = row.role;
        name.append(' ', badge);
      }
      name.append(node('small', row.label === row.number ? (row.parent || '详图') : row.number));
      const children = data.parts.filter(part => part.parent === row.number)
        .sort((a, b) => a.lookup.localeCompare(b.lookup, undefined, {numeric:true}));
      const read = node('button', children.length ? '查看子件' : '按此编号读图');
      read.type = 'button';
      read.className = 'text-link';
      read.onclick = async () => {
        if (children.length) {
          const first = [...$('wholeCatalogRows').rows].find(tr => tr.dataset.number === children[0].number);
          first?.querySelector('button')?.focus();
          return;
        }
        read.disabled = true;
        try {
          const branch = await submit(drawingUrl + data.read_id + '/fork', {});
          openPanel('drawingWorkbench');
          await drawingIntake.load(branch.read_id, row);
        } catch (error) {
          status.textContent = error.message;
        } finally {
          read.disabled = false;
        }
      };
      const action = node('td', '');
      action.append(read);
      tr.append(name, node('td', row.quantity ?? '待核对'), node('td', row.pages.join('、')), action);
      return tr;
    }));
    syncProgress();
  }

  function download(blob, name) {
    const url = URL.createObjectURL(blob);
    const link = node('a', '');
    link.href = url;
    link.download = name;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
  }

  function renderJob(record) {
    job = record;
    $('wholeResult').hidden = false;
    const states = {confirmed:'待执行',queued:'排队中',running:'执行中',accepted:'已通过',
      failed:'未通过',interrupted:'已中断'};
    const stages = {
      checking: '核对来源',
      parts: '建模与绑定零件',
      assembly_motion: job.motion_poses ? '总装与运动采样' : '总装与便携重开',
    };
    const scope = job.assembly_scope === 'all_bom' ? '图册 BOM' : job.assembly_scope === 'custom' ? '自由装配' : '已确认子集';
    const placementOnly = job.instances > 1 && job.mates === 0;
    $('wholeJobSummary').textContent = [
      `${job.name} · ${states[job.status]} · ${scope}`,
      `${job.part_types} 种零件、${job.instances} 个实例、${job.mates} 条配合`,
      job.motion_poses ? `运动采样 ${job.passed_motion_poses ?? '待核验'}/${job.motion_poses}`
        : placementOnly ? '仅排位' : '静态装配',
      stages[job.stage], job.current_part, job.error,
    ].filter(Boolean).join(' · ');
    const run = $('wholeRun');
    run.hidden = job.status !== 'confirmed';
    run.textContent = job.motion_poses ? '生成总装并核验运动' : placementOnly ? '生成并核验排位' : '生成并核验静态总装';
    syncProgress();
    if (!$('wholeWorkbench').hidden) workbenchTasks.setLocation('whole=' + job.id);
    const hasPdf = Boolean(job.has_pdf ?? job.has_drawing);
    const hasSlddrw = Boolean(job.has_slddrw ?? job.has_drawing);
    const hasViews = Boolean(job.has_views);
    if (job.status === 'accepted' && hasViews) {
      if (viewsJobId !== record.id || !viewsObjectUrl) {
        const targetId = record.id;
        fetch(jobUrl + targetId + '/files/views', {headers})
          .then(res => (res.ok ? res.blob() : null))
          .then(blob => {
            if (!blob || job?.id !== targetId) return;
            clearWholeViews();
            viewsJobId = targetId;
            viewsObjectUrl = URL.createObjectURL(blob);
            const card = $('wholeViewsCard');
            const img = $('wholeViewsImg');
            const link = $('wholeViewsLink');
            if (img) {
              img.src = viewsObjectUrl;
              img.onclick = () => window.open(viewsObjectUrl, '_blank');
            }
            if (link) link.href = viewsObjectUrl;
            if (card) card.hidden = false;
          })
          .catch(() => {});
      }
    } else {
      clearWholeViews();
    }
    if (job.status === 'accepted' && Number(job.motion_poses) > 0) {
      if (motionJobId !== record.id) {
        const targetId = record.id;
        const expectedCount = Number(job.motion_poses);
        fetch(jobUrl + targetId + '/files/evidence', {headers})
          .then(res => (res.ok ? res.json() : null))
          .then(evidence => {
            if (!evidence || job?.id !== targetId) return;
            const samples = evidence?.portable_verification?.motion_samples;
            motionJobId = targetId;
            renderMotionSamples(samples, expectedCount);
          })
          .catch(() => {});
      }
    } else {
      clearWholeMotion();
    }
    const roles = job.status === 'accepted'
      ? {
        assembly_zip: '下载总装 ZIP',
        ...(hasViews ? {views: '总装四视图 PNG'} : {}),
        ...(hasPdf ? {pdf: '总装工程图 PDF'} : {}),
        ...(hasSlddrw ? {slddrw: '总装工程图 SLDDRW'} : {}),
        evidence: '核验报告',
        bom: 'BOM CSV',
      }
      : job.status === 'failed' ? {diagnostic: '下载原生诊断'} : {};
    $('wholeDownloads').replaceChildren(...Object.entries(roles).map(([role, label]) => {
      const button = node('button', label);
      button.type = 'button';
      button.className = role === 'assembly_zip' ? 'button primary' : 'button';
      button.onclick = async () => {
        button.disabled = true;
        try {
          const response = await fetch(jobUrl + record.id + '/files/' + role, {headers});
          if (!response.ok) throw new Error('该记录暂不可下载。');
          const names = {
            assembly_zip: 'assembly.zip', views: 'assembly_views.png', pdf: 'assembly.pdf', slddrw: 'assembly.slddrw',
            evidence: 'acceptance.json', bom: 'bom.csv', diagnostic: 'diagnostic.json',
          };
          download(await response.blob(), names[role]);
        } catch (error) {
          status.textContent = error.message;
        } finally {
          button.disabled = false;
        }
      };
      return button;
    }));
    clearTimeout(poll);
    if (['queued','running'].includes(job.status)) poll = setTimeout(async () => {
      if (job?.id !== record.id) return;
      try {
        const update = await workbenchTasks.load(jobUrl + record.id);
        if (job?.id === record.id) renderJob(update);
      } catch (error) {
        status.textContent = '暂时无法更新运行状态，可重新打开任务查看。';
      }
    }, 1200);
  }

  async function loadCatalogList(showPicker = false) {
    const token = ++listRequest;
    const picker = $('wholeCatalogPicker');
    const pickerStatus = $('wholePickerStatus');
    const list = $('wholeCatalogList');
    const toggle = $('wholeToggleList');
    if (showPicker) picker.hidden = false;
    pickerStatus.textContent = '正在读取已保存图册…';
    try {
      const rows = await workbenchTasks.load(catalogsUrl);
      if (token !== listRequest) return;
      toggle.hidden = !rows.length;
      if (!rows.length) {
        list.replaceChildren();
        pickerStatus.textContent = '';
        picker.hidden = true;
        if (!catalog && !job) status.textContent = '请先上传总装图或图册，再识别零件清单。';
        return;
      }
      list.replaceChildren(...rows.map(item => {
        const li = node('li', '');
        const button = node('button', '');
        button.type = 'button';
        button.className = 'recent-task';
        const summary = item.parsed
          ? `${item.pages} 页 · ${item.bom_count} 条明细（${item.subassembly_count} 子装 / ${item.standard_count} 标准件）· ${item.detail_count} 详图`
          : `${item.pages} 页 · 点击识别零件清单`;
        const time = node('time', new Date(item.updated * 1000).toLocaleString('zh-CN', {
          month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
        }));
        button.append(node('strong', item.drawing), node('span', summary), time, node('span', '›'));
        button.onclick = () => {
          picker.hidden = true;
          open(item.read_id);
        };
        li.append(button);
        return li;
      }));
      pickerStatus.textContent = '';
      if (!catalog && !job) {
        picker.hidden = false;
        status.textContent = '请选择下方已保存的图册，或上传新图册。';
      }
    } catch {
      if (token === listRequest) pickerStatus.textContent = '暂时无法读取已保存图册，请重试。';
    }
  }

  function syncCatalogMode(isCustom) {
    customMode = Boolean(isCustom);
    if ($('wholeCatalogCard')) $('wholeCatalogCard').hidden = customMode;
    if ($('wholeLoadDraft')) $('wholeLoadDraft').hidden = customMode;
    if ($('wholeTemplate')) $('wholeTemplate').hidden = customMode;
  }

  async function openCustom() {
    ++request;
    clearTimeout(poll);
    clearWholeViews();
    clearWholeMotion();
    linkedSourceReadId = null;
    job = undefined;
    catalog = undefined;
    draftStarted = true;
    setView();
    $('wholeCatalogPicker').hidden = true;
    $('wholeContent').hidden = false;
    $('wholeResult').hidden = true;
    $('wholeVisionForm').reset();
    $('wholePlanForm').reset();
    importId++;
    planReading = false;
    importError = '';
    syncCatalogMode(true);
    const starter = {
      scope: 'custom',
      parts: [{number: 'P-01', file: '', quantity: 1, source_page: 1, path: '', sha256: ''}],
      assembly: {name: '自定义装配', top_parts: [], mates: [], motion_poses: [], stackup_checks: []},
    };
    editor?.load(starter);
    syncProgress();
    status.textContent = '正在加载本机可用零件列表…';
    const ok = await refreshSources();
    status.textContent = ok
      ? '空白自由装配已就绪：挑选已保存任务或原生 SLDPRT → 补齐实例并一键自动堆叠 → 勾选核对后即可生成总装。'
      : sourceError;
    loadCatalogList(false);
  }

  async function openWithStagedParts(options = {}) {
    const items = Array.isArray(options.items) && options.items.length ? options.items : stagedBuiltParts;
    if (!items.length) return openCustom();
    const token = ++request;
    clearTimeout(poll);
    clearWholeViews();
    clearWholeMotion();
    linkedSourceReadId = options.sourceReadId || linkedSourceReadId || null;
    job = undefined;
    catalog = undefined;
    draftStarted = true;
    setView();
    $('wholeCatalogPicker').hidden = true;
    $('wholeContent').hidden = false;
    $('wholeResult').hidden = true;
    $('wholeVisionForm').reset();
    $('wholePlanForm').reset();
    importId++;
    planReading = false;
    importError = '';
    syncCatalogMode(true);
    status.textContent = `正在导入 ${items.length} 件已建零件并读取三维包络…`;
    const ok = await refreshSources();
    if (token !== request) return;
    const usedFiles = new Set();
    const usedNumbers = new Set();
    const usedAliases = new Set();
    const idPose = window.assemblyBuilder?.eulerToPose?.([0, 0, 0], [0, 0, 0])
      || [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0];
    const parts = [];
    const topParts = [];
    items.forEach((item, idx) => {
      const rawNum = String(item.number || '').trim().slice(0, 32);
      let num = rawNum || `P-${String(idx + 1).padStart(2, '0')}`;
      let nSeq = 2;
      while (usedNumbers.has(num.toLowerCase())) num = `${rawNum || 'P'}-${nSeq++}`;
      usedNumbers.add(num.toLowerCase());
      const rawQty = Math.round(Number(item.quantity));
      const qty = Math.min(96 - topParts.length, Number.isFinite(rawQty) && rawQty >= 1 && rawQty <= 96 ? rawQty : 1);
      if (qty < 1) return;
      const baseAlias = `P${String(idx + 1).padStart(2, '0')}`;
      const file = asciiAssemblyFileName(item.file || item.name, idx, usedFiles);
      parts.push({number: num, file, quantity: qty, source_page: 1, path: item.path, sha256: item.sha256});
      for (let k = 0; k < qty; k++) {
        let alias = k === 0 ? baseAlias : `${baseAlias}_${k + 1}`;
        let aSeq = k + 2;
        while (usedAliases.has(alias.toLowerCase())) alias = `${baseAlias}_${aSeq++}`;
        usedAliases.add(alias.toLowerCase());
        topParts.push({alias, file, fixed: topParts.length === 0, pose: idPose.slice()});
      }
    });
    const firstLabel = String(items[0]?.name || items[0]?.file || '自由零件').replace(/\.sldprt$/i, '').slice(0, 24);
    const asmName = items.length === 1 ? `${firstLabel}_装配` : `${firstLabel}等${items.length}件总装`;
    const plan = {
      scope: 'custom',
      parts,
      assembly: {name: asmName, top_parts: topParts, mates: [], motion_poses: [], stackup_checks: []},
    };
    const axis = options.axis || 'z';
    let stackRes = {moved: 0, axis};
    if (topParts.length >= 2 && window.assemblyBuilder?.autoStackInstances) {
      stackRes = window.assemblyBuilder.autoStackInstances(plan, cachedSources, {axis});
      window.assemblyBuilder.autoSuggestMates?.(plan, cachedSources);
    }
    const unmatched = window.assemblyBuilder?.inspectPlan?.(plan)?.disconnected || [];
    editor?.load(plan);
    syncProgress();
    status.textContent = ok
      ? (stackRes.moved
        ? `已导入 ${items.length} 件自由零件并沿 +${stackRes.axis.toUpperCase()} 轴排位。已推荐 ${plan.assembly.mates.length} 条配合。`
          + (unmatched.length ? `请为 ${unmatched.join('、')} 补选配合面。` : '请核对配合后提交。')
        : `已直达导入 ${items.length} 件自由零件；可继续在「自由零件工坊」添加更多件，或直接勾选核对生成总装。`)
      : sourceError;
    loadCatalogList(false);
  }

  async function open(readId, jobId) {
    const token = ++request;
    clearTimeout(poll);
    clearWholeViews();
    clearWholeMotion();
    job = undefined;
    catalog = undefined;
    draftStarted = false;
    syncCatalogMode(false);
    setView();
    if (readId || jobId) workbenchTasks.setLocation(jobId ? 'whole=' + jobId : 'catalog=' + readId);
    $('wholeCatalogPicker').hidden = true;
    $('wholeContent').hidden = true;
    $('wholeResult').hidden = true;
    $('wholeVisionForm').reset();
    $('wholePlanForm').reset();
    importId++;
    planReading = false;
    editor?.clear();
    syncProgress();
    status.textContent = '正在读取图册和方案…';
    try {
      const existing = jobId ? await workbenchTasks.load(jobUrl + jobId) : null;
      if (existing && !existing.read_id) {
        if (token !== request) return;
        syncCatalogMode(true);
        $('wholeContent').hidden = false;
        renderJob(existing);
        status.textContent = '';
        loadCatalogList(false);
        return;
      }
      const data = await workbenchTasks.load(drawingUrl + (existing?.read_id || readId) + '/catalog');
      if (token !== request) return;
      syncCatalogMode(false);
      renderCatalog(data);
      if (existing) renderJob(existing);
      status.textContent = '';
      loadCatalogList(false);
    } catch (error) {
      if (token === request) status.textContent = error.message;
    }
  }

  $('wholeNewCustom')?.addEventListener('click', openCustom);
  $('wholeUpload').onclick = () => workbenchTasks.newDrawing();
  $('wholeToggleList').onclick = () => {
    const picker = $('wholeCatalogPicker');
    const opening = picker.hidden;
    picker.hidden = !opening;
    if (opening) loadCatalogList(true);
  };
  $('wholeVisionForm').onsubmit = async event => {
    event.preventDefault();
    if (!catalog) return;
    const lines = $('wholeVisionPages').value.trim().split(/[ ,，、]+/);
    if (lines.length > 3 || !lines.every(value => /^\d+$/.test(value))) {
      status.textContent = '请填写 1 至 3 个原图页码。';
      return;
    }
    const button = $('wholeVision');
    button.disabled = true;
    const item = catalog;
    status.textContent = '正在识别所选图页…';
    try {
      const payload = {consent: true, pages: lines.map(Number)};
      const aiHeaders = await workbenchAI.headers(payload);
      if (!payload.provider) throw new Error('请点击「配置视觉 AI」，保存支持图片输入的模型后重试。');
      const updated = await submit(drawingUrl + item.read_id + '/catalog', payload, aiHeaders);
      if (catalog === item) renderCatalog(updated);
      status.textContent = '';
    } catch (error) {
      status.textContent = error.message;
    } finally {
      $('wholeVisionConsent').checked = false;
      button.disabled = false;
    }
  };
  $('wholeTemplate').onclick = async () => {
    if (!catalog) return;
    const item = catalog;
    const button = $('wholeTemplate');
    button.disabled = true;
    try {
      const plan = await workbenchTasks.load(drawingUrl + item.read_id + '/plan-draft');
      download(new Blob([JSON.stringify(plan, null, 2) + '\n'], {type:'application/json'}), 'assembly-plan.json');
      if (catalog === item) {
        draftStarted = true;
        syncProgress();
        status.textContent = '草稿已请求下载。也可直接载入编辑器，完成后勾选核对提交。';
      }
    } catch (error) {
      status.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  };
  $('wholeLoadDraft')?.addEventListener('click', async event => {
    if (!catalog || !editor) return;
    const button = event.currentTarget;
    const item = catalog;
    const revision = editorRevision;
    const importing = importId;
    button.disabled = true;
    status.textContent = '正在读取图册草稿与可用零件…';
    try {
      const [plan, sourcesReady] = await Promise.all([
        workbenchTasks.load(drawingUrl + item.read_id + '/plan-draft'), refreshSources(),
      ]);
      if (catalog !== item || revision !== editorRevision || importing !== importId) return;
      $('wholePlanFile').value = '';
      editor.load(plan);
      status.textContent = sourcesReady ? '草稿已载入。请先绑定零件来源，再核对实例和配合。'
        : '草稿已载入。请刷新可用零件以加载来源下拉选项。';
    } catch (error) {
      if (catalog === item) status.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
  $('wholeExportPlan')?.addEventListener('click', () => {
    try {
      const data = JSON.stringify(editor.read(), null, 2);
      download(new Blob([data + '\n'], {type:'application/json'}), 'assembly-plan.json');
    } catch (error) { status.textContent = error.message; }
  });
  async function runSpatialAutoLayout(mode) {
    if (!editor?.loaded) return;
    let plan;
    try { plan = editor.read(); } catch (err) { status.textContent = err.message; return; }
    const geomBtn = $('wholeAutoLayoutGeom');
    const visBtn = $('wholeAutoLayoutVision');
    const readId = catalog?.read_id || linkedSourceReadId || null;
    if (mode === 'vision' && !readId) {
      status.textContent = '请先载入整机图册或从多零件合图批量拆入后再启用视觉 AI 空间装配。';
      return;
    }
    if (geomBtn) geomBtn.disabled = true;
    if (visBtn) visBtn.disabled = true;
    status.textContent = mode === 'vision'
      ? '正在结合总装图调用视觉 AI 推导空间装配关系与精确位姿…'
      : '正在按零件孔轴参考面计算同心对齐与跨轴空间位姿…';
    try {
      const payload = {
        plan,
        mode,
        read_id: mode === 'vision' ? readId : null,
        page: 1,
        enable_motion: Boolean($('wholeAutoLayoutMotion')?.checked),
        consent: true,
      };
      const aiHeaders = mode === 'vision' && window.workbenchAI ? (await window.workbenchAI.headers(payload) || {}) : {};
      const res = await submit(jobUrl + 'auto-layout', payload, aiHeaders);
      if (res?.plan) {
        editor.load(res.plan);
        status.textContent = res.summary || '空间自动装配已完成，请核对位姿与配合后提交。';
      }
    } catch (error) {
      status.textContent = error.message;
    } finally {
      syncSpatialButtons();
    }
  }
  $('wholeAutoLayoutGeom')?.addEventListener('click', () => runSpatialAutoLayout('geometry'));
  $('wholeAutoLayoutVision')?.addEventListener('click', () => runSpatialAutoLayout('vision'));
  $('wholePlanFile').addEventListener('change', async () => {
    const file = $('wholePlanFile').files[0];
    const token = ++importId;
    importError = '';
    planReading = Boolean(editor && file);
    syncProgress();
    if (!planReading) return;
    try {
      if (file.size > 512 * 1024) throw new Error('方案文件最大为 512 KB。');
      const text = await file.text();
      if (token !== importId) return;
      editor.load(text);
      editor.read();
      status.textContent = '已导入方案，后续以编辑器当前内容提交。';
      refreshSources();
    } catch (error) {
      if (token !== importId) return;
      importError = error.message;
      status.textContent = importError;
    } finally {
      if (token === importId) planReading = false;
    }
  });
  document.addEventListener('workbench-environment-change', syncProgress);
  $('wholePlanForm').onsubmit = async event => {
    event.preventDefault();
    const file = $('wholePlanFile').files[0];
    if ((!catalog && !customMode) || !$('wholeReviewed').checked) return;
    if (planReading || importError) { status.textContent = importError || '请等方案导入完成后提交。'; return; }
    if (!editor?.loaded && !file) { status.textContent = '请载入或导入装配方案。'; return; }
    if (!editor?.loaded && file.size > 512 * 1024) { status.textContent = '方案文件最大为 512 KB。'; return; }
    const id = catalog?.read_id;
    const isCustom = customMode;
    const revision = editorRevision;
    const button = $('wholePrepare');
    button.disabled = true;
    try {
      const plan = editor?.loaded ? editor.read() : JSON.parse(await file.text());
      const endpoint = isCustom ? jobUrl + 'custom' : drawingUrl + id + '/whole-assembly';
      const drawAssembly = Boolean($('wholeDrawAssembly')?.checked);
      const reqBody = drawAssembly ? {plan, reviewed: true, draw_assembly: true, drawing_paper: 'A3'} : {plan, reviewed: true};
      const prepared = await submit(endpoint, reqBody);
      if (isCustom ? !customMode : catalog?.read_id !== id) return;
      if (editorRevision === revision) {
        renderJob(prepared);
        status.textContent = '方案已确认，可启动原生执行。';
      } else status.textContent = '提交后方案又有改动。请核对当前版本并重新确认。';
    } catch (error) {
      status.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  };
  $('wholeRun').onclick = async () => {
    if (!job || job.status !== 'confirmed' || $('wholeRun').disabled) return;
    const id = job.id;
    runningRequest = id;
    syncProgress();
    try {
      const queued = await submit(jobUrl + id + '/run', {});
      if (job?.id === id) renderJob(queued);
      status.textContent = '';
    } catch (error) {
      status.textContent = error.message;
    } finally {
      if (runningRequest === id) runningRequest = undefined;
      syncProgress();
    }
  };
  window.wholeAssembly = {
    open, openCustom, openWithStagedParts, openJob: id => open(null, id),
    addBuiltPart,
    stagedParts: () => stagedBuiltParts.map(item => ({...item})),
    clearStagedParts: () => { stagedBuiltParts = []; notifyStagedParts(); },
    resume() {
      setView();
      if (catalog) {
        workbenchTasks.setLocation(job ? 'whole=' + job.id : 'catalog=' + catalog.read_id);
      } else if (customMode) {
        if (job) workbenchTasks.setLocation('whole=' + job.id);
      } else {
        $('wholeContent').hidden = true;
        $('wholeResult').hidden = true;
        syncProgress();
        loadCatalogList(true);
      }
    },
  };
})();
