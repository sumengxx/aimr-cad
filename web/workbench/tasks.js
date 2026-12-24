(() => {
  const headers = {'X-AIMR-Drawing': '1'};
  const intakeUrl = '/api/workbench/drawing-reads/';
  const list = $('recentTaskList');
  const files = $('flangeFiles');
  const defaultDownloads = files.parentElement;
  let reviewKey;
  let reviewName;
  let listRequest = 0;
  let navigation = 0;
  let showAllTasks = false;
  let cachedRows = [];
  const RECENT_TASKS_LIMIT = 5;

  function element(tag, text, className) {
    const node = document.createElement(tag);
    node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  async function load(url) {
    const response = await fetch(url, {headers, cache: 'no-store'});
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : '本地工作台请求失败。');
    return data;
  }

  function setLocation(value) {
    history.replaceState(null, '', location.pathname + location.search + (value ? '#' + value : ''));
  }

  function steps(target, current, problem = false, complete = false) {
    target.replaceChildren(...['资料', '尺寸核对', '生成', '验收'].map((label, index) => {
      const item = element('li', label);
      item.dataset.step = index < current || complete ? 'done' : index === current ? 'current' : 'pending';
      if (index === current) {
        item.setAttribute('aria-current', 'step');
        if (problem) item.dataset.step = 'problem';
      }
      return item;
    }));
  }

  function sourcePreview(container, record, options = {}) {
    if (container.dataset.readId === record.read_id && Number(container.dataset.pages) === record.pages) {
      if (options.allowCrop && container._setCrop) container._setCrop(record.scope?.crop || null, false);
      return;
    }
    container.dataset.readId = record.read_id;
    container.dataset.pages = record.pages;
    container.replaceChildren($('drawingPreviewTemplate').content.cloneNode(true));
    const find = id => container.querySelector('[data-source="' + id + '"]');
    const name = find('name'), status = find('status'), image = find('image'), zoom = find('zoom');
    const prev = find('prev'), next = find('next'), pageLabel = find('page'), download = find('download'), fork = find('fork');
    const jump = find('jump'), cropToggle = find('cropToggle'), stage = find('stage'), cropBox = find('cropBox');
    const part = container.firstElementChild;
    let page = record.scope?.crop?.page || record.scope?.pages?.[0] || 1, previewRequest = 0;
    let cropping = false, dragStart = null, activeCrop = options.allowCrop ? (record.scope?.crop || null) : null;
    name.title = record.drawing;
    image.alt = '原图预览 · ' + record.drawing;
    jump.hidden = record.pages < 4;
    if (cropToggle) cropToggle.hidden = !options.allowCrop;

    function syncCropBox(box = activeCrop) {
      if (!cropBox) return;
      const show = Boolean(box && box.page === page && !image.hidden);
      cropBox.hidden = !show;
      if (!show) return;
      cropBox.style.left = (box.x * 100).toFixed(2) + '%';
      cropBox.style.top = (box.y * 100).toFixed(2) + '%';
      cropBox.style.width = (box.w * 100).toFixed(2) + '%';
      cropBox.style.height = (box.h * 100).toFixed(2) + '%';
    }

    function setCrop(nextCrop, notify = true) {
      activeCrop = nextCrop;
      syncCropBox();
      if (notify && options.onCropChange) options.onCropChange(activeCrop);
    }

    function setCropping(enabled) {
      cropping = Boolean(enabled);
      if (cropToggle) {
        cropToggle.setAttribute('aria-pressed', String(cropping));
        cropToggle.textContent = cropping ? '拖拽框选中…' : '框选裁切';
      }
      if (stage) stage.classList.toggle('cropping', cropping);
    }

    container._setCrop = setCrop;
    if (options.allowCrop && cropToggle && stage) {
      cropToggle.onclick = () => setCropping(!cropping);
      const relPoint = event => {
        const rect = image.getBoundingClientRect();
        if (!rect.width || !rect.height) return null;
        return {
          x: Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width)),
          y: Math.max(0, Math.min(1, (event.clientY - rect.top) / rect.height)),
        };
      };
      stage.addEventListener('pointerdown', event => {
        if (!cropping || image.hidden || event.button !== 0) return;
        const pt = relPoint(event);
        if (!pt) return;
        event.preventDefault();
        dragStart = pt;
        stage.setPointerCapture?.(event.pointerId);
        syncCropBox({page, x: pt.x, y: pt.y, w: 0, h: 0});
      });
      stage.addEventListener('pointermove', event => {
        if (!dragStart) return;
        const pt = relPoint(event);
        if (!pt) return;
        syncCropBox({
          page,
          x: Math.min(dragStart.x, pt.x),
          y: Math.min(dragStart.y, pt.y),
          w: Math.abs(pt.x - dragStart.x),
          h: Math.abs(pt.y - dragStart.y),
        });
      });
      const finishDrag = event => {
        if (!dragStart) return;
        const pt = relPoint(event) || dragStart;
        const x = Math.min(dragStart.x, pt.x), y = Math.min(dragStart.y, pt.y);
        const w = Math.abs(pt.x - dragStart.x), h = Math.abs(pt.y - dragStart.y);
        dragStart = null;
        if (w >= 0.05 && h >= 0.05) {
          setCrop({
            page,
            x: Number(x.toFixed(4)),
            y: Number(y.toFixed(4)),
            w: Number(w.toFixed(4)),
            h: Number(h.toFixed(4)),
          });
          setCropping(false);
        } else {
          syncCropBox();
          status.textContent = '框选区域太小，请重新拖拽框选（至少占页面 5%）。';
        }
      };
      stage.addEventListener('pointerup', finishDrag);
      stage.addEventListener('pointercancel', () => { dragStart = null; syncCropBox(); });
    }
    for (let i = 1; i <= record.pages; i++) {
      const option = element('option', '第 ' + i + ' 页');
      option.value = i;
      jump.append(option);
    }

    async function renderPage() {
      const request = ++previewRequest;
      prev.disabled = page <= 1;
      next.disabled = page >= record.pages;
      jump.value = page;
      pageLabel.textContent = '第 ' + page + ' / ' + record.pages + ' 页';
      status.textContent = '正在加载原图…';
      image.hidden = zoom.hidden = true;
      try {
        // Inline JPEGs can be opened or saved by the browser without exposing other local files.
        const response = await fetch(intakeUrl + record.read_id + '/preview/' + page, {headers});
        if (!response.ok) throw new Error();
        const blob = await response.blob();
        if (!part.isConnected || request !== previewRequest) return;
        const reader = new FileReader();
        reader.onload = () => {
          if (!part.isConnected || request !== previewRequest) return;
          image.src = reader.result;
          image.hidden = false;
          status.textContent = '';
          zoom.hidden = false;
          syncCropBox();
        };
        reader.onerror = () => { status.textContent = '原图预览暂不可用，可下载核对。'; };
        reader.readAsDataURL(blob);
        zoom.onclick = event => {
          event.preventDefault();
          const url = URL.createObjectURL(blob);
          window.open(url, '_blank', 'noopener');
          setTimeout(() => URL.revokeObjectURL(url), 60_000);
        };
        zoom.href = '#';
      } catch {
        if (part.isConnected && request === previewRequest) status.textContent = '原图预览暂不可用，可下载核对。';
      }
    }
    prev.onclick = () => { page -= 1; renderPage(); };
    next.onclick = () => { page += 1; renderPage(); };
    jump.onchange = () => { page = Number(jump.value); renderPage(); };
    download.onclick = async () => {
      download.disabled = true;
      try {
        const response = await fetch(intakeUrl + record.read_id + '/original', {headers});
        if (!response.ok) throw new Error();
        const url = URL.createObjectURL(await response.blob());
        const a = element('a', '');
        a.href = url;
        a.download = record.drawing;
        a.click();
        setTimeout(() => URL.revokeObjectURL(url), 60_000);
      } catch {
        status.textContent = '原图下载失败，请刷新任务后重试。';
      } finally {
        download.disabled = false;
      }
    };
    fork.hidden = record.pages <= 1 || container.id !== 'taskDrawingPreview';
    fork.onclick = async () => {
      fork.disabled = true;
      try {
        const response = await post(intakeUrl + record.read_id + '/fork', {}, headers);
        if (response.status !== 200) throw new Error('无法复用图册，请核对原文件。');
        await openDrawing(response.data.read_id);
      } catch (error) {
        status.textContent = error.message;
      } finally {
        fork.disabled = false;
      }
    };
    renderPage();
  }

  function renderTaskList(rows) {
    const kind = {drawing: '按图重建', drawing_intake: '按图重建', requirements: '需求 JSON', text: '文字建模', whole: '整机任务'};
    const readStatus = {uploaded: '资料已保存', reading: '正在读图', read_failed: '读图待重试', review: '待核对尺寸'};
    const hasOverflow = rows.length > RECENT_TASKS_LIMIT;
    const visibleRows = hasOverflow && !showAllTasks ? rows.slice(0, RECENT_TASKS_LIMIT) : rows;
    list.replaceChildren(...visibleRows.map(row => {
      const li = element('li', '');
      const a = element('a', '', 'recent-task');
      const type = row.kind === 'drawing_intake' ? 'drawing' : row.kind === 'whole' ? 'whole' : 'task';
      a.href = '#' + type + '=' + row.id;
      a.dataset.taskId = row.id;
      a.append(element('strong', row.title), element('span', kind[row.kind]),
        element('span', readStatus[row.status] || flangeStates[row.status] || row.status, 'task-state'));
      a.lastElementChild.dataset.state = row.status;
      const time = element('time', new Date(row.updated * 1000).toLocaleString('zh-CN', {
        month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
      }));
      time.dateTime = new Date(row.updated * 1000).toISOString();
      a.append(time, element('span', '›', 'task-link-chevron'));
      a.lastElementChild.setAttribute('aria-hidden', 'true');
      a.addEventListener('click', event => {
        if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        if (type === 'drawing') openDrawing(row.id);
        else if (type === 'whole') wholeAssembly.openJob(row.id);
        else openTask(row.id);
      });
      li.append(a);
      return li;
    }));
    let toggle = $('recentTasksToggleBtn');
    if (hasOverflow) {
      if (!toggle) {
        toggle = element('button', '', 'text-link');
        toggle.id = 'recentTasksToggleBtn';
        toggle.type = 'button';
        toggle.addEventListener('click', () => {
          showAllTasks = !showAllTasks;
          renderTaskList(cachedRows);
        });
        list.after(toggle);
      }
      toggle.textContent = showAllTasks ? '收起历史任务' : `展开全部 ${rows.length} 条历史任务`;
      toggle.setAttribute('aria-expanded', String(showAllTasks));
    } else if (toggle) {
      toggle.remove();
    }
  }

  async function refreshList() {
    const request = ++listRequest;
    const status = $('taskListStatus');
    $('refreshTaskList').disabled = true;
    status.textContent = '正在读取任务…';
    try {
      const rows = await load('/api/workbench/tasks');
      if (request !== listRequest) return;
      cachedRows = rows;
      renderTaskList(rows);
      status.textContent = rows.length ? '' : '暂无任务。';
    } catch {
      if (request === listRequest) status.textContent = '暂时无法读取任务，请重试。';
    } finally {
      if (request === listRequest) $('refreshTaskList').disabled = false;
    }
  }

  function clearText() {
    if (flangePending) return false;
    flangeTask = null;
    flangeEditing = flangeNeedsRefresh = false;
    reviewKey = undefined;
    localStorage.removeItem('aimr-flange-task');
    $('flangeText').value = '';
    $('partAnswer').value = '';
    $('taskEntryStatus').textContent = '';
    $('workbenchTaskGrid').hidden = true;
    setTaskLayout(false, '文字建模');
    syncFlangeButtons();
    return true;
  }

  function newText() {
    if (clearText()) {
      openPanel('workbench');
      $('flangeText').focus();
    }
  }

  function newDrawing() {
    drawingIntake.reset();
    openPanel('drawingWorkbench');
  }

  async function openDrawing(id) {
    openPanel('drawingWorkbench');
    await drawingIntake.load(id);
  }

  async function openTask(id) {
    const request = ++navigation;
    const status = $('taskListStatus');
    status.textContent = '正在打开任务…';
    try {
      const task = await load('/api/part-tasks/' + id);
      if (request !== navigation) return;
      if (flangePending && flangeTask?.task_id !== id) throw new Error('请等当前操作结束，再切换任务。');
      status.textContent = '';
      adoptWorkbenchTask(task);
      openPanel('workbench');
      $('workbenchTitle').focus();
    } catch (error) {
      if (request !== navigation) return;
      if ($('taskHome').hidden) openPanel('taskHome');
      status.textContent = error.message;
    }
  }

  function setTaskLayout(drawing, title) {
    $('workbenchTitle').textContent = title;
    $('taskReview').hidden = !drawing;
    $('textTaskControls').hidden = drawing;
    if (!$('workbenchAIDialog')) $('modelSettings').hidden = drawing && $('drawingSettingsReturn').hidden;
    if (!$('workbench').hidden) {
      $('navDrawing').setAttribute('aria-pressed', String(drawing));
      $('navWorkbench').setAttribute('aria-pressed', String(!drawing));
    }
    const target = drawing ? $('taskDeliverables') : defaultDownloads;
    if (files.parentElement !== target) target.append(files);
  }

  function number(value) {
    return value == null ? '—' : String(Number(value.toFixed(4)));
  }

  async function onTask(task) {
    const drawing = Boolean(task.drawing_sources?.length);
    const accepted = verifiedOutput(task);
    const key = [task.task_id, task.plan_version, accepted].join(':');
    setTaskLayout(drawing, drawing ? (reviewKey === key && reviewName) || '按图重建' : '文字建模');
    if (!$('workbench').hidden) setLocation('task=' + task.task_id);
    if (!drawing) {
      reviewKey = undefined;
      return;
    }
    $('taskGeometryLimitation').textContent = task.geometry_limitation || '';
    $('taskGeometryLimitation').hidden = !task.geometry_limitation;
    const problem = ['failed', 'interrupted'].includes(task.status);
    steps($('taskReviewSteps'), accepted ? 3 : 2, problem, accepted);
    $('taskGenerate').hidden = task.status !== 'confirmed';
    $('taskGenerate').textContent = task.geometry_limitation ? '生成原生试件' : '生成原生零件';
    syncFlangeButtons();
    if (reviewKey === key) return;
    reviewKey = key;
    reviewName = undefined;
    const status = $('taskReviewStatus');
    $('taskReviewGrid').hidden = true;
    status.textContent = '正在读取原图及核对记录…';
    try {
      const record = await load('/api/part-tasks/' + task.task_id + '/drawing-review');
      if (reviewKey !== key) return;
      const partNumber = record.scope?.part_number;
      $('workbenchTitle').textContent = reviewName = partNumber ? partNumber + ' · ' + record.drawing : record.drawing;
      sourcePreview($('taskDrawingPreview'), record);
      const counts = $('taskAcceptance');
      counts.replaceChildren();
      for (const [id, label] of [['observed', '保存前'], ['reopened', '只读重开']]) {
        const result = record.checks[id];
        if (result) counts.append(element('span', label + ' · ' + result.passed + '/' + result.total + ' 通过'));
      }
      counts.hidden = !counts.children.length;
      const sourceRows = task.family === 'reviewed_drawing'
        ? record.annotations.map(row => ({label: row.label, evidence: row, measurements: []})) : record.rows;
      $('taskMeasuredRows').replaceChildren(...sourceRows.map(row => {
        const tr = element('tr', '');
        const head = element('th', row.label);
        head.scope = 'row';
        const source = element('td', row.evidence?.mark ?? '人工核对补充');
        if (row.evidence) source.append(element('small', '第 ' + row.evidence.page + ' 页 · ' + row.evidence.view));
        const values = [...new Set(row.measurements.map(number))];
        const measured = values.length ? values.join(' / ') + ' mm' : '—';
        tr.append(head, source, element('td', row.confirmed == null ? '—' : number(row.confirmed) + ' mm'),
          element('td', measured + (row.measurements.length > 1 && values.length === 1 ? ' × ' + row.measurements.length : '')));
        return tr;
      }));
      status.textContent = '';
      $('taskReviewGrid').hidden = false;
    } catch (error) {
      if (reviewKey === key) status.textContent = error.message;
    }
  }

  function onPanel(panel) {
    navigation++;
    if (!$('workbenchAIDialog')) $('drawingSettingsReturn').hidden = true;
    if (panel === 'taskHome') {
      setLocation('');
      refreshList();
    } else if (panel === 'workbench') {
      setLocation(flangeTask ? 'task=' + flangeTask.task_id : '');
      if (flangeTask) onTask(flangeTask);
    } else if (panel === 'drawingWorkbench') {
      setLocation(drawingIntake.id ? 'drawing=' + drawingIntake.id : '');
    } else if (panel !== 'wholeWorkbench') {
      setLocation('');
    }
  }

  $('taskGenerate').onclick = () => $('flangeRun').click();
  $('refreshTaskList').onclick = refreshList;
  window.workbenchTasks = {load, steps, sourcePreview, newText, newDrawing, openTask, onTask, onPanel, setLocation};
  const deepLink = /^#(task|drawing|catalog|whole)=([a-f0-9]{32})$/.exec(location.hash);
  if (deepLink?.[1] === 'task') openTask(deepLink[2]);
  else if (deepLink?.[1] === 'drawing') openDrawing(deepLink[2]);
  else if (deepLink?.[1] === 'catalog') wholeAssembly.open(deepLink[2]);
  else if (deepLink?.[1] === 'whole') wholeAssembly.openJob(deepLink[2]);
  else refreshList();
})();
