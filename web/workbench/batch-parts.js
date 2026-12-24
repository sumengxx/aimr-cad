(() => {
  const MAX_BATCH_ITEMS = 16;
  const MIN_BOX_SIDE = 0.025;
  const BOX_COLORS = [
    '#3b82f6', '#10b981', '#f59e0b', '#ec4899',
    '#8b5cf6', '#06b6d4', '#ef4444', '#84cc16',
  ];

  function round4(n) {
    return Math.round(n * 10000) / 10000;
  }

  function boxIoU(a, b) {
    if (!a || !b) return 0;
    const x1 = Math.max(a.x, b.x);
    const y1 = Math.max(a.y, b.y);
    const x2 = Math.min(a.x + a.w, b.x + b.w);
    const y2 = Math.min(a.y + a.h, b.y + b.h);
    const inter = Math.max(0, x2 - x1) * Math.max(0, y2 - y1);
    if (inter <= 0) return 0;
    const union = a.w * a.h + b.w * b.h - inter;
    return union > 0 ? inter / union : 0;
  }

  function normalizeBox(raw) {
    if (!raw || typeof raw !== 'object') return null;
    const x0 = Number(raw.x);
    const y0 = Number(raw.y);
    const w0 = Number(raw.w);
    const h0 = Number(raw.h);
    if (![x0, y0, w0, h0].every(Number.isFinite)) return null;
    const x = Math.max(0, Math.min(1 - MIN_BOX_SIDE, x0));
    const y = Math.max(0, Math.min(1 - MIN_BOX_SIDE, y0));
    const w = Math.min(w0, 1 - x);
    const h = Math.min(h0, 1 - y);
    if (w < MIN_BOX_SIDE || h < MIN_BOX_SIDE) return null;
    return {x: round4(x), y: round4(y), w: round4(w), h: round4(h)};
  }

  function clampQuantity(raw) {
    const n = Math.round(Number(raw));
    return Number.isFinite(n) && n >= 1 && n <= 96 ? n : 1;
  }

  function normalizeRegion(raw, fallbackIndex = 1) {
    const box = normalizeBox(raw?.box || raw);
    if (!box) return null;
    const idx = Math.max(1, Math.round(Number(raw?.index) || fallbackIndex));
    const partNumber = String(raw?.part_number ?? '').trim().slice(0, 32) || `P-${String(idx).padStart(2, '0')}`;
    const name = String(raw?.name ?? '').trim().slice(0, 64) || `零件${idx}`;
    const notes = String(raw?.notes ?? '').trim().slice(0, 120);
    return {
      id: String(raw?.id || `reg_${idx}_${Math.round(box.x * 1000)}_${Math.round(box.y * 1000)}`),
      selected: raw?.selected !== false,
      part_number: partNumber,
      name,
      quantity: clampQuantity(raw?.quantity ?? 1),
      box,
      notes,
      color: BOX_COLORS[(idx - 1) % BOX_COLORS.length],
    };
  }

  function mergeDetectedRegions(existing, detected) {
    const out = [];
    const pushIfNew = raw => {
      if (out.length >= MAX_BATCH_ITEMS) return;
      const reg = normalizeRegion(raw, out.length + 1);
      if (!reg) return;
      if (out.some(prev => boxIoU(prev.box, reg.box) > 0.85)) return;
      reg.color = BOX_COLORS[out.length % BOX_COLORS.length];
      out.push(reg);
    };
    (Array.isArray(existing) ? existing : []).forEach(pushIfNew);
    (Array.isArray(detected) ? detected : []).forEach(pushIfNew);
    return out;
  }

  const COTS_METRIC_RE = /\bM(3|4|5|6|8|10|12|14|16|20|24)(?:\s*[x×*]\s*(?:[\d.]+\s*[x×*]\s*)?(\d{1,3}))?\b/i;
  const COTS_BEARING_RE = /\b(620[4-9]|621[0-2]|630[4-9]|631[0-2]|3020[5-9]|3021[0-5])\b/;

  function detectCotsShortcut(name = '', partNumber = '') {
    const text = `${partNumber || ''} ${name || ''}`.trim();
    if (!text) return null;
    const low = text.toLowerCase();
    const mm = text.match(COTS_METRIC_RE);
    if (/(hex\s*nut|hexagon\s*nut|iso\s*4034|gb\/t\s*6170|gb6170|六角螺母|螺母)/i.test(low) && mm) {
      return {family: 'hex_nut', spec: `M${mm[1]}`, label: `GB/T 6170 六角螺母 M${mm[1]}`};
    }
    if (/(socket\s*head|shcs|gb\/t\s*70\.1|gb70|din\s*912|iso\s*4762|内六角)/i.test(low) && mm) {
      return {family: 'socket_head_cap_screw', spec: `M${mm[1]}`, length_mm: mm[2] ? Number(mm[2]) : null, label: `GB/T 70.1 内六角螺钉 M${mm[1]}`};
    }
    if (/(hex\s*bolt|hexagon\s*bolt|gb\/t\s*5782|gb5782|iso\s*4014|六角螺栓)/i.test(low) && mm) {
      return {family: 'hex_bolt', spec: `M${mm[1]}`, length_mm: mm[2] ? Number(mm[2]) : null, label: `GB/T 5782 六角螺栓 M${mm[1]}`};
    }
    if (/(flat\s*washer|washer|gb\/t\s*97\.1|gb97|iso\s*7089|平垫圈|垫圈)/i.test(low) && mm) {
      return {family: 'flat_washer', spec: `M${mm[1]}`, label: `GB/T 97.1 平垫圈 M${mm[1]}`};
    }
    if (/(bearing|轴承|skf|gb\/t\s*276|gb\/t\s*297)/i.test(low)) {
      const bm = text.match(COTS_BEARING_RE);
      if (bm) return {family: 'rolling_bearing', spec: bm[1], label: `滚动轴承 ${bm[1]}`};
    }
    return null;
  }

  function groupRegionsByPart(regions) {
    const list = (Array.isArray(regions) ? regions : []).filter(item => item && item.selected !== false);
    const groups = [];
    const byKey = new Map();
    list.forEach((reg, idx) => {
      const rawBoxes = Array.isArray(reg.boxes) && reg.boxes.length
        ? reg.boxes.map(normalizeBox).filter(Boolean)
        : [normalizeBox(reg.box || reg)].filter(Boolean);
      if (!rawBoxes.length) throw new Error(`第 ${idx + 1} 个零件区域尺寸过小，请重新框选。`);
      const pnum = String(reg.part_number || `P-${String(idx + 1).padStart(2, '0')}`).trim().slice(0, 32);
      const name = String(reg.name || `零件${idx + 1}`).trim().slice(0, 64);
      const qty = clampQuantity(reg.quantity);
      const key = pnum.toLowerCase();
      if (key && byKey.has(key)) {
        const g = byKey.get(key);
        rawBoxes.forEach(b => { if (g.boxes.length < 6) g.boxes.push(b); });
        if (!g.name && name) g.name = name;
        g.quantity = Math.max(g.quantity, qty);
      } else {
        const entry = {
          part_number: pnum,
          name,
          quantity: qty,
          boxes: rawBoxes.slice(0, 6),
          cots_shortcut: detectCotsShortcut(name, pnum),
        };
        groups.push(entry);
        if (key) byKey.set(key, entry);
      }
    });
    return groups;
  }

  function buildCropBatchPayload(regions, page = 1, opts = {}) {
    const groups = groupRegionsByPart(regions);
    if (!groups.length) throw new Error('请至少勾选或框选 1 个零件区域再拆分。');
    if (groups.length > MAX_BATCH_ITEMS) {
      throw new Error(`单次批量拆分最多支持 ${MAX_BATCH_ITEMS} 个零件区域，请取消部分勾选后分批执行。`);
    }
    const items = groups.map(g => {
      const b0 = g.boxes[0];
      const row = {
        part_number: g.part_number,
        name: g.name,
        quantity: g.quantity,
        x: b0.x,
        y: b0.y,
        w: b0.w,
        h: b0.h,
      };
      if (g.boxes.length > 1) {
        row.boxes = g.boxes;
      }
      if (opts.upscale && Number(opts.upscale) >= 1 && Number(opts.upscale) <= 3) {
        row.upscale = Number(opts.upscale);
      }
      return row;
    });
    const out = {page: Math.max(1, Math.round(Number(page) || 1)), items};
    if (opts.auto_upscale !== undefined) out.auto_upscale = Boolean(opts.auto_upscale);
    return out;
  }

  function createQueueItems(cropResponse) {
    const rows = Array.isArray(cropResponse?.items) ? cropResponse.items : [];
    return rows.map((row, idx) => {
      const viewCount = Number(row.view_count) || (Array.isArray(row.boxes) ? row.boxes.length : 1);
      const upFac = Number(row.upscale_factor) || 1.0;
      const cots = row.cots_shortcut || detectCotsShortcut(row.name, row.part_number);
      const tags = [];
      if (viewCount > 1) tags.push(`合并 ${viewCount} 视图`);
      if (upFac > 1.05) tags.push(`${upFac}×高清`);
      if (cots) tags.push(`🔩 可直调国标库(${cots.spec})`);
      return {
        uid: `q_${idx + 1}_${String(row.read_id || '').slice(0, 8)}`,
        index: idx + 1,
        selected: true,
        part_number: String(row.part_number || `P-${String(idx + 1).padStart(2, '0')}`).trim(),
        name: String(row.name || `零件${idx + 1}`).trim(),
        quantity: clampQuantity(row.quantity),
        read_id: String(row.read_id || ''),
        read: row.read || {read_id: row.read_id, pages: 1, drawing: `${row.name || 'part'}.png`},
        preview_url: String(row.preview_url || (row.read_id ? `/api/workbench/drawing-reads/${row.read_id}/preview/1` : '')),
        box: normalizeBox(row.box),
        boxes: Array.isArray(row.boxes) ? row.boxes.map(normalizeBox).filter(Boolean) : undefined,
        view_count: viewCount,
        upscale_factor: upFac,
        cots_shortcut: cots,
        status: 'pending',
        message: tags.length ? `待建模（${tags.join(' · ')}）` : '待批量全自动建模',
        instruction: null,
        binding: null,
        views_url: null,
        dims_mm: [],
        verdict: null,
        attempts: 0,
      };
    });
  }

  function buildPartPrompt(item) {
    const pnum = String(item?.part_number || '').trim();
    const name = String(item?.name || '').trim();
    const title = [pnum && `件号 ${pnum}`, name].filter(Boolean).join(' · ') || '单个零件';
    return `请严格按照所附高清局部工程图还原单个零件（${title}）的全部可见几何特征、内外腔、孔位与毫米尺寸；未标注尺寸不得猜测；回转类零件（阀座/阀瓣/轴套/阶梯轴/螺柱）优先用单个 revolve 完整画出含内孔、台阶与锥面的封闭半剖截面，空心件所有截面顶点 x 必须 ≥ 内孔半径 r_in（严禁从 x=0 起笔封死内孔），避免另用 cut_revolve 切内孔；零件 name 设为「${name || pnum || '拆分零件'}」。`;
  }

  function isBuiltSolidReady(bldData) {
    if (!bldData || typeof bldData !== 'object') return false;
    if (bldData.ok === true) return true;
    const rep = bldData.report;
    if (!rep || typeof rep !== 'object') return false;
    const warnings = Array.isArray(rep.warnings) ? rep.warnings : [];
    const binding = bldData.native_binding;
    return Boolean(
      rep.save_ok === true
      && rep.bodies === 1
      && rep.dims_ok !== false
      && warnings.length === 0
      && binding?.path && binding?.sha256
    );
  }

  function planningBlock(response) {
    const data = response?.data || {};
    const detail = typeof data.detail === 'string' ? data.detail : '';
    if (data.out_of_scope || data.clarify_blockers?.length || data.spec_card?.ready_to_build === false ||
        ['clarify_required', 'audit_failed'].includes(data.protocol_status) ||
        (response?.status === 422 && detail.startsWith('请先确认建模要求。'))) {
      return data.out_of_scope_reason || data.clarify_blockers?.[0]?.message || detail || '请确认尺寸并通过方案校验。';
    }
    return '';
  }

  function toStagedAssemblyItems(queue) {
    const items = [];
    for (const row of (Array.isArray(queue) ? queue : [])) {
      if (row?.status !== 'done' || !row?.binding?.path || !row?.binding?.sha256) continue;
      items.push({
        number: row.part_number || '',
        name: row.name || row.binding.name || row.binding.file || '拆分零件',
        quantity: clampQuantity(row.quantity),
        path: row.binding.path,
        sha256: row.binding.sha256,
        file: row.binding.file || '',
        dims_mm: Array.isArray(row.dims_mm) && row.dims_mm.length ? [...row.dims_mm] : (row.binding.dims_mm || []),
      });
    }
    return items;
  }

  function queueSummary(queue) {
    const list = Array.isArray(queue) ? queue : [];
    let pending = 0, running = 0, done = 0, failed = 0, readyForAssembly = 0;
    for (const row of list) {
      if (row.status === 'running') running++;
      else if (row.status === 'done') {
        done++;
        if (row.binding?.path && row.binding?.sha256) readyForAssembly++;
      } else if (row.status === 'failed') failed++;
      else pending++;
    }
    return {total: list.length, pending, running, done, failed, readyForAssembly};
  }

  function mount(ctx) {
    const doc = ctx?.document || (typeof document !== 'undefined' ? document : null);
    if (!doc) return null;
    const byId = id => doc.getElementById(id);
    const dialog = byId('workshopBatchDialog');
    const stage = byId('workshopBatchStage');
    const img = byId('workshopBatchImg');
    const overlay = byId('workshopBatchOverlay');
    const draftRect = byId('workshopBatchDraftRect');
    const readout = byId('workshopBatchReadout');
    const regionList = byId('workshopBatchRegionList');
    const detectBtn = byId('workshopBatchDetectBtn');
    const clearBoxesBtn = byId('workshopBatchClearBoxesBtn');
    const confirmBtn = byId('workshopBatchConfirm');
    const queueCard = byId('workshopBatchQueueCard');
    const queueSummaryEl = byId('workshopBatchQueueSummary');
    const queueStatusEl = byId('workshopBatchQueueStatus');
    const queueListEl = byId('workshopBatchQueueList');
    const runBtn = byId('workshopBatchRunBtn');
    const stopBtn = byId('workshopBatchStopBtn');
    const assembleBtn = byId('workshopBatchAssembleBtn');
    if (!dialog || !stage || !img) return null;

    let regions = [];
    let selectedId = null;
    let dragStart = null;
    let draftBox = null;
    let currentPage = 1;
    let sourceReadId = null;
    let dialogImgUrl = null;
    let detecting = false;
    let cropping = false;
    let queue = [];
    let queueRunning = false;
    let queueStopRequested = false;
    const previewUrls = new Map();

    function revokePreviewUrls() {
      for (const url of previewUrls.values()) {
        try { URL.revokeObjectURL(url); } catch {}
      }
      previewUrls.clear();
    }

    function setReadout(text) {
      if (readout) readout.textContent = text;
    }

    function renderOverlay() {
      if (!overlay) return;
      overlay.replaceChildren();
      regions.forEach((reg, idx) => {
        const div = doc.createElement('div');
        const active = reg.id === selectedId;
        const dim = reg.selected === false;
        div.style.cssText = [
          'position:absolute',
          `left:${(reg.box.x * 100).toFixed(2)}%`,
          `top:${(reg.box.y * 100).toFixed(2)}%`,
          `width:${(reg.box.w * 100).toFixed(2)}%`,
          `height:${(reg.box.h * 100).toFixed(2)}%`,
          `border:${active ? 3 : 2}px ${dim ? 'dashed' : 'solid'} ${reg.color}`,
          `background:${dim ? 'rgba(148,163,184,0.10)' : 'rgba(59,130,246,0.12)'}`,
          'box-sizing:border-box',
          'pointer-events:auto',
          'cursor:pointer',
          active ? 'z-index:3' : 'z-index:1',
        ].join(';');
        const tag = doc.createElement('span');
        tag.textContent = `#${idx + 1} ${reg.part_number}${reg.name ? ' · ' + reg.name : ''}`;
        tag.style.cssText = [
          'position:absolute', 'left:0', 'top:0',
          `background:${reg.color}`, 'color:#fff',
          'font-size:11px', 'font-weight:600', 'padding:1px 5px',
          'border-bottom-right-radius:4px', 'white-space:nowrap',
          'max-width:100%', 'overflow:hidden', 'text-overflow:ellipsis',
        ].join(';');
        div.append(tag);
        div.addEventListener('pointerdown', ev => {
          ev.stopPropagation();
          selectedId = reg.id;
          renderDialogState();
        });
        overlay.append(div);
      });
    }

    function renderRegionList() {
      if (!regionList) return;
      regionList.replaceChildren();
      if (!regions.length) {
        const p = doc.createElement('p');
        p.className = 'note';
        p.textContent = '暂无零件框：点左上角「AI 自动识别合图零件框」，或直接在左侧图上按住左键拖拽添加。';
        regionList.append(p);
        return;
      }
      regions.forEach((reg, idx) => {
        const card = doc.createElement('div');
        const active = reg.id === selectedId;
        card.style.cssText = [
          'padding:8px', 'border-radius:8px',
          `border:1px solid ${active ? reg.color : 'var(--line)'}`,
          active ? 'background:rgba(59,130,246,0.08)' : 'background:rgba(255,255,255,0.02)',
          'display:flex', 'flex-direction:column', 'gap:6px',
        ].join(';');
        card.onclick = () => {
          if (selectedId !== reg.id) {
            selectedId = reg.id;
            renderOverlay();
          }
        };

        const head = doc.createElement('div');
        head.style.cssText = 'display:flex;align-items:center;justify-content:space-between;gap:6px';
        const left = doc.createElement('label');
        left.style.cssText = 'display:flex;align-items:center;gap:6px;font-weight:600;font-size:13px;cursor:pointer';
        const chk = doc.createElement('input');
        chk.type = 'checkbox';
        chk.checked = reg.selected !== false;
        chk.onchange = () => {
          reg.selected = chk.checked;
          renderDialogState();
        };
        const badge = doc.createElement('span');
        badge.textContent = `#${idx + 1}`;
        badge.style.cssText = `background:${reg.color};color:#fff;padding:1px 6px;border-radius:4px;font-size:11px`;
        left.append(chk, badge);
        const del = doc.createElement('button');
        del.type = 'button';
        del.className = 'text-link';
        del.textContent = '删除';
        del.style.fontSize = '12px';
        del.onclick = ev => {
          ev.stopPropagation();
          regions = regions.filter(item => item.id !== reg.id);
          if (selectedId === reg.id) selectedId = regions[0]?.id || null;
          renderDialogState();
        };
        head.append(left, del);

        const row = doc.createElement('div');
        row.style.cssText = 'display:grid;grid-template-columns:68px 1fr 56px;gap:6px';
        const numIn = doc.createElement('input');
        numIn.type = 'text';
        numIn.value = reg.part_number;
        numIn.placeholder = '件号';
        numIn.setAttribute('aria-label', `第${idx + 1}件件号`);
        numIn.oninput = () => { reg.part_number = numIn.value.trim().slice(0, 32); renderOverlay(); };

        const nameIn = doc.createElement('input');
        nameIn.type = 'text';
        nameIn.value = reg.name;
        nameIn.placeholder = '零件名称';
        nameIn.setAttribute('aria-label', `第${idx + 1}件名称`);
        nameIn.oninput = () => { reg.name = nameIn.value.trim().slice(0, 64); renderOverlay(); };

        const qtyIn = doc.createElement('input');
        qtyIn.type = 'number';
        qtyIn.min = '1';
        qtyIn.max = '96';
        qtyIn.step = '1';
        qtyIn.value = String(reg.quantity);
        qtyIn.title = '装配件数';
        qtyIn.setAttribute('aria-label', `第${idx + 1}件数量`);
        qtyIn.onchange = () => {
          reg.quantity = clampQuantity(qtyIn.value);
          qtyIn.value = String(reg.quantity);
        };
        row.append(numIn, nameIn, qtyIn);

        card.append(head, row);
        if (reg.notes) {
          const note = doc.createElement('div');
          note.className = 'note';
          note.style.fontSize = '12px';
          note.textContent = reg.notes;
          card.append(note);
        }
        regionList.append(card);
      });
    }

    function renderDialogState() {
      renderOverlay();
      renderRegionList();
      const selectedCount = regions.filter(r => r.selected !== false).length;
      if (confirmBtn) {
        confirmBtn.disabled = detecting || cropping || selectedCount < 1 || selectedCount > MAX_BATCH_ITEMS;
        confirmBtn.textContent = cropping
          ? '正在无损批量裁切…'
          : `确认拆分 ${selectedCount} 件并载入批量队列`;
      }
      if (detectBtn) detectBtn.disabled = detecting || cropping;
      if (clearBoxesBtn) clearBoxesBtn.disabled = detecting || cropping || !regions.length;
    }

    function syncDraftRect(box) {
      if (!draftRect) return;
      if (!box || box.w < 0.01 || box.h < 0.01) {
        draftRect.hidden = true;
        return;
      }
      draftRect.hidden = false;
      draftRect.style.left = (box.x * 100).toFixed(2) + '%';
      draftRect.style.top = (box.y * 100).toFixed(2) + '%';
      draftRect.style.width = (box.w * 100).toFixed(2) + '%';
      draftRect.style.height = (box.h * 100).toFixed(2) + '%';
    }

    function relPoint(ev) {
      const rect = img.getBoundingClientRect();
      if (!rect.width || !rect.height) return null;
      return {
        x: Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width)),
        y: Math.max(0, Math.min(1, (ev.clientY - rect.top) / rect.height)),
      };
    }

    stage.addEventListener('pointerdown', ev => {
      if (ev.button !== 0 || detecting || cropping) return;
      const pt = relPoint(ev);
      if (!pt) return;
      dragStart = pt;
      draftBox = {x: pt.x, y: pt.y, w: 0, h: 0};
      stage.setPointerCapture?.(ev.pointerId);
      syncDraftRect(draftBox);
    });
    stage.addEventListener('pointermove', ev => {
      if (!dragStart) return;
      const pt = relPoint(ev);
      if (!pt) return;
      draftBox = {
        x: Math.min(dragStart.x, pt.x),
        y: Math.min(dragStart.y, pt.y),
        w: Math.abs(pt.x - dragStart.x),
        h: Math.abs(pt.y - dragStart.y),
      };
      syncDraftRect(draftBox);
    });
    const finishDrag = () => {
      if (!dragStart) return;
      const box = normalizeBox(draftBox);
      dragStart = null;
      draftBox = null;
      syncDraftRect(null);
      if (!box) {
        setReadout('拖拽区域过小，请拉出更大的零件框。');
        return;
      }
      if (regions.length >= MAX_BATCH_ITEMS) {
        setReadout(`最多支持同时拆分 ${MAX_BATCH_ITEMS} 个零件框。`);
        return;
      }
      const nextIdx = regions.length + 1;
      const added = normalizeRegion({index: nextIdx, box}, nextIdx);
      if (added) {
        added.id = `reg_manual_${Date.now()}_${nextIdx}`;
        regions.push(added);
        selectedId = added.id;
        setReadout(`已手动添加 #${regions.length}（${added.part_number}），可继续拖拽框选或点右下角确认拆分。`);
        renderDialogState();
      }
    };
    stage.addEventListener('pointerup', finishDrag);
    stage.addEventListener('pointercancel', finishDrag);

    async function loadThumb(item, imgEl) {
      if (!item.preview_url || !imgEl) return;
      if (previewUrls.has(item.read_id)) {
        imgEl.src = previewUrls.get(item.read_id);
        return;
      }
      try {
        const res = await fetch(item.preview_url, {headers: {'X-AIMR-Drawing': '1'}});
        if (!res.ok) return;
        const url = URL.createObjectURL(await res.blob());
        previewUrls.set(item.read_id, url);
        imgEl.src = url;
      } catch {}
    }

    function renderQueue() {
      if (!queueCard || !queueListEl) return;
      if (!queue.length) {
        queueCard.hidden = true;
        queueListEl.replaceChildren();
        return;
      }
      queueCard.hidden = false;
      const sum = queueSummary(queue);
      if (queueSummaryEl) {
        queueSummaryEl.textContent = `共 ${sum.total} 件 · 已建成 ${sum.done} · 待建 ${sum.pending}${sum.failed ? ` · 失败 ${sum.failed}` : ''}`;
      }
      const blocked = Boolean(ctx.isNativeBlocked?.());
      const busy = Boolean(ctx.isBusy?.()) || queueRunning;
      if (runBtn) {
        const runnable = sum.pending + sum.failed;
        runBtn.disabled = busy || blocked || runnable === 0;
        runBtn.textContent = queueRunning
          ? '批量建模队列执行中…'
          : (runnable ? `▶ 一键批量全自动建模（${runnable} 件）` : '✓ 队列全部已建成');
      }
      if (stopBtn) {
        stopBtn.hidden = !queueRunning;
        stopBtn.disabled = !queueRunning || queueStopRequested;
      }
      if (assembleBtn) {
        assembleBtn.hidden = sum.readyForAssembly === 0;
        assembleBtn.disabled = busy;
        assembleBtn.textContent = `前往装配工坊一键联装（已建成 ${sum.readyForAssembly} 件）›`;
      }

      const statusLabels = {pending: '待建模', running: '建模中…', done: '✓ 已通过', failed: '✗ 待微调'};
      const statusColors = {pending: '#64748b', running: '#2563eb', done: '#16a34a', failed: '#dc2626'};

      queueListEl.replaceChildren(...queue.map(item => {
        const row = doc.createElement('div');
        row.style.cssText = 'display:grid;grid-template-columns:72px minmax(0,1fr);gap:10px;padding:8px;border:1px solid var(--line);border-radius:8px;align-items:center';
        const thumb = doc.createElement('img');
        thumb.alt = item.name;
        thumb.style.cssText = 'width:72px;height:54px;object-fit:contain;border-radius:6px;border:1px solid var(--line);background:#141920';
        loadThumb(item, thumb);

        const body = doc.createElement('div');
        body.style.cssText = 'display:flex;flex-direction:column;gap:4px;min-width:0';
        const top = doc.createElement('div');
        top.style.cssText = 'display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap';
        const title = doc.createElement('strong');
        title.textContent = `${item.part_number} · ${item.name} ×${item.quantity}`;
        title.style.fontSize = '13px';
        const pill = doc.createElement('span');
        pill.textContent = statusLabels[item.status] || item.status;
        pill.style.cssText = `font-size:12px;font-weight:600;color:${statusColors[item.status] || '#64748b'}`;
        top.append(title, pill);

        const msg = doc.createElement('div');
        msg.className = 'note';
        msg.style.fontSize = '12px';
        msg.textContent = item.message || '';

        const actions = doc.createElement('div');
        actions.className = 'helper-actions';
        actions.style.marginTop = '2px';

        const loadBtn = doc.createElement('button');
        loadBtn.type = 'button';
        loadBtn.className = 'text-link';
        loadBtn.textContent = '载入工坊微调';
        loadBtn.disabled = busy;
        loadBtn.onclick = () => {
          ctx.loadPartIntoWorkshop?.(item);
        };
        actions.append(loadBtn);

        if (item.status !== 'running') {
          const singleBtn = doc.createElement('button');
          singleBtn.type = 'button';
          singleBtn.className = 'text-link';
          singleBtn.textContent = item.status === 'done' ? '重跑此件' : '单独建模';
          singleBtn.disabled = busy || blocked;
          singleBtn.onclick = () => runQueue([item]);
          actions.append(singleBtn);
        }

        const rmBtn = doc.createElement('button');
        rmBtn.type = 'button';
        rmBtn.className = 'text-link';
        rmBtn.textContent = '移出';
        rmBtn.disabled = busy;
        rmBtn.onclick = () => {
          queue = queue.filter(q => q.uid !== item.uid);
          renderQueue();
        };
        actions.append(rmBtn);

        body.append(top, msg, actions);
        row.append(thumb, body);
        return row;
      }));
    }

    async function runOneItem(item) {
      function stopForReview(response) {
        const reason = planningBlock(response);
        if (!reason) return false;
        item.status = 'failed';
        item.message = reason;
        renderQueue();
        return true;
      }

      item.status = 'running';
      item.attempts = (item.attempts || 0) + 1;
      item.message = '1/3 正在调用多模态 AI 规划特征树…';
      renderQueue();
      ctx.onItemStart?.(item);

      const fastMode = Boolean(ctx.getFastMode?.());
      const maxRounds = Math.max(1, Math.min(2, Number(ctx.getMaxRounds?.() || 1)));
      const promptText = buildPartPrompt(item);

      const llmResp = await ctx.post('/api/llm', {
        text: promptText, read_id: item.read_id, page: 1, fast_mode: fastMode,
      }, {'X-AIMR-AI-Settings': '1'});
      if (stopForReview(llmResp)) return {ok: false, stopAll: false};
      if (llmResp.status !== 200 || !llmResp.data?.instruction) {
        item.status = 'failed';
        item.message = typeof llmResp.data?.detail === 'string' ? llmResp.data.detail : '特征树规划失败';
        renderQueue();
        return {ok: false, stopAll: false};
      }
      let instr = llmResp.data.instruction;
      item.instruction = instr;
      ctx.onInstruction?.(instr);

      for (let round = 1; round <= maxRounds + 1; round++) {
        if (queueStopRequested) {
          item.status = 'pending';
          item.message = '已按用户请求暂停';
          renderQueue();
          return {ok: false, stopAll: true};
        }
        item.message = `2/3 第 ${round} 轮 SolidWorks 原生建模中…`;
        renderQueue();
        const bld = await ctx.post('/api/build', {instruction: instr, draw: false, preview: true});
        const dlList = bld.status === 200 ? (bld.data?.downloads || []) : [];
        const stlUrl = dlList.find(d => d.role === 'stl')?.url || null;

        if (bld.status === 200 && isBuiltSolidReady(bld.data)) {
          const rep = bld.data.report || {};
          const needsReviewNote = bld.data?.ok !== true && rep.delivery_status === 'needs_review' ? '（含原图复核提示）' : '';
          const dims = Array.isArray(rep.dims_mm) ? rep.dims_mm : [];
          const dimsText = dims.length ? dims.join('×') + ' mm' : '已成型';
          item.dims_mm = dims;
          item.views_url = bld.data.views_url || null;
          item.binding = bld.data.native_binding || null;
          if (item.views_url) ctx.onViews?.(item.views_url, `${item.part_number} ${item.name} · 第 ${round} 轮`);

          if (!stlUrl || queueStopRequested) {
            item.status = 'done';
            item.message = `已通过${needsReviewNote}（${dimsText}）`;
            if (item.binding) ctx.onPartBuilt?.(item);
            renderQueue();
            return {ok: true, stopAll: queueStopRequested};
          }

          item.message = `3/3 第 ${round} 轮视觉 AI 对照原图自检中（${dimsText}）…`;
          renderQueue();
          const aud = await ctx.post('/api/workbench/visual-audit', {
            stl: stlUrl, read_id: item.read_id, page: 1, instruction: instr, notes: promptText,
          }, {'X-AIMR-AI-Settings': '1'});
          const verdict = aud.status === 200 ? aud.data?.verdict : 'uncertain';
          const summary = aud.status === 200 ? (aud.data?.summary || '') : '';
          item.verdict = verdict;
          if (aud.status === 200 && aud.data?.views_url) {
            item.views_url = aud.data.views_url;
            ctx.onViews?.(item.views_url, `${item.part_number} · ${verdict === 'match' ? '✅ 一致' : 'ℹ️ 已建成'}`);
          }
          if (verdict === 'match' || verdict === 'uncertain' || round > maxRounds) {
            item.status = 'done';
            item.message = `${verdict === 'match' ? '视觉自检一致' : '原生已成型'}${needsReviewNote}（${dimsText}）${summary ? ' · ' + summary.slice(0, 48) : ''}`;
            if (item.binding) ctx.onPartBuilt?.(item);
            renderQueue();
            return {ok: true, stopAll: false};
          }
          // mismatch -> dual-image repair
          const discrepancies = aud.data?.discrepancies || [];
          const repairMsg = [summary, ...discrepancies, aud.data?.repair_instruction || ''].filter(Boolean).join('；');
          item.message = `第 ${round} 轮发现差异，正在双图自动修模…`;
          renderQueue();
          const repResp = await ctx.post('/api/workbench/feature-tree/repair', {
            instruction: instr, stage: 'visual_audit', step: `批量队列第 ${round} 轮视觉修模`,
            message: repairMsg, detail: {verdict, discrepancies, measured_dims_mm: dims},
            read_id: item.read_id, page: 1, stl: stlUrl,
          }, {'X-AIMR-AI-Settings': '1'});
          if (stopForReview(repResp)) return {ok: false, stopAll: false};
          if (repResp.status !== 200 || !repResp.data?.instruction) {
            item.status = 'done';
            item.message = `原生已成型（${dimsText}，自动修模跳过，可进工坊微调）`;
            if (item.binding) ctx.onPartBuilt?.(item);
            renderQueue();
            return {ok: true, stopAll: false};
          }
          instr = repResp.data.instruction;
          item.instruction = instr;
          ctx.onInstruction?.(instr);
        } else {
          const detail = bld.data?.detail;
          const rep = bld.data?.report;
          const errMsg = bld.status !== 200
            ? (typeof detail === 'string' ? detail : (detail?.message || `HTTP ${bld.status}`))
            : ((rep?.warnings || []).join('；') || '建模未通过');
          if (ctx.isNonGeometryBuildError?.(bld.status, errMsg)) {
            item.status = 'failed';
            item.message = 'SolidWorks 环境或守卫拦截，已安全停止队列：' + errMsg.slice(0, 80);
            renderQueue();
            return {ok: false, stopAll: true};
          }
          if (round > maxRounds) {
            item.status = 'failed';
            item.message = '已达修模上限：' + errMsg.slice(0, 90);
            renderQueue();
            return {ok: false, stopAll: false};
          }
          item.message = `第 ${round} 轮建模报错，正在 AI 自动修复…`;
          renderQueue();
          const repResp = await ctx.post('/api/workbench/feature-tree/repair', {
            instruction: instr, stage: 'build', step: `批量队列第 ${round} 轮修错`,
            message: errMsg, detail: bld.data || {},
            read_id: item.read_id, page: 1, stl: stlUrl,
          }, {'X-AIMR-AI-Settings': '1'});
          if (stopForReview(repResp)) return {ok: false, stopAll: false};
          if (repResp.status !== 200 || !repResp.data?.instruction) {
            item.status = 'failed';
            item.message = '自动修错失败：' + errMsg.slice(0, 80);
            renderQueue();
            return {ok: false, stopAll: false};
          }
          instr = repResp.data.instruction;
          item.instruction = instr;
          ctx.onInstruction?.(instr);
        }
      }
      return {ok: item.status === 'done', stopAll: false};
    }

    async function runQueue(subset) {
      if (queueRunning || ctx.isBusy?.()) return;
      const targets = Array.isArray(subset) && subset.length
        ? subset
        : queue.filter(item => item.status === 'pending' || item.status === 'failed');
      if (!targets.length) return;
      queueRunning = true;
      queueStopRequested = false;
      ctx.setBusy?.(true);
      if (queueStatusEl) queueStatusEl.textContent = `正在顺序执行批量建模（共 ${targets.length} 件）…`;
      renderQueue();
      try {
        for (const item of targets) {
          if (queueStopRequested) break;
          const res = await runOneItem(item);
          if (res.stopAll) break;
        }
        const sum = queueSummary(queue);
        if (queueStatusEl) {
          queueStatusEl.textContent = queueStopRequested
            ? `已停止批量队列：已建成 ${sum.done}/${sum.total} 件。`
            : `批量队列执行完成：已建成 ${sum.done}/${sum.total} 件${sum.readyForAssembly ? '，可点击上方按钮一键前往装配工坊联装！' : '。'}`;
        }
      } finally {
        queueRunning = false;
        queueStopRequested = false;
        ctx.setBusy?.(false);
        renderQueue();
      }
    }

    async function openDialog(readId, page = 1) {
      if (!readId || ctx.isBusy?.()) return;
      sourceReadId = readId;
      currentPage = Math.max(1, Number(page) || 1);
      setReadout('正在加载高清原图…');
      renderDialogState();
      try {
        const resp = await fetch(`/api/workbench/drawing-reads/${encodeURIComponent(readId)}/preview/${currentPage}`, {
          headers: {'X-AIMR-Drawing': '1'},
        });
        if (!resp.ok) throw new Error('无法加载原图预览。');
        const blob = await resp.blob();
        if (dialogImgUrl) URL.revokeObjectURL(dialogImgUrl);
        dialogImgUrl = URL.createObjectURL(blob);
        img.src = dialogImgUrl;
        setReadout(regions.length
          ? `已加载 ${regions.length} 个候选框：可勾选/改名/调整数量，或继续在图上拖拽添加。`
          : '点击上方「AI 自动识别合图零件框」一键框出全部零件，或在图上按住左键拖拽手动添加。');
        if (typeof dialog.showModal === 'function') dialog.showModal();
        else dialog.setAttribute('open', '');
      } catch (err) {
        ctx.showStatus?.(err?.message || '无法打开批量拆分窗口。');
      }
    }

    function closeDialog() {
      dragStart = null;
      draftBox = null;
      syncDraftRect(null);
      if (dialog.open && typeof dialog.close === 'function') dialog.close();
      else dialog.removeAttribute('open');
    }

    byId('workshopBatchClose')?.addEventListener('click', closeDialog);
    byId('workshopBatchCancel')?.addEventListener('click', closeDialog);
    clearBoxesBtn?.addEventListener('click', () => {
      regions = [];
      selectedId = null;
      setReadout('已清空全部零件框，可重新 AI 识别或拖拽框选。');
      renderDialogState();
    });

    detectBtn?.addEventListener('click', async () => {
      if (!sourceReadId || detecting || cropping) return;
      detecting = true;
      setReadout('正在调用视觉 AI 扫描合图并定位各独立零件区域（约 10–30 秒）…');
      renderDialogState();
      try {
        const payload = {page: currentPage, consent: true};
        const aiHeaders = window.workbenchAI ? await window.workbenchAI.headers(payload) : {};
        const resp = await ctx.post(
          `/api/workbench/drawing-reads/${encodeURIComponent(sourceReadId)}/detect-parts`,
          payload,
          {'X-AIMR-Drawing': '1', ...aiHeaders},
        );
        if (resp.status !== 200 || !Array.isArray(resp.data?.parts)) {
          throw new Error(typeof resp.data?.detail === 'string' ? resp.data.detail : '视觉 AI 识别零件区域失败。');
        }
        const detected = resp.data.parts;
        if (!detected.length) {
          setReadout('未检测到多个独立零件详图区域，可直接在左侧图上按住左键手动拖拽框选。');
        } else {
          regions = mergeDetectedRegions([], detected);
          selectedId = regions[0]?.id || null;
          setReadout(`AI 已识别 ${regions.length} 个独立零件区域：可勾选要建模的件、修改名称/数量或手动补框。`);
        }
      } catch (err) {
        setReadout(err?.message || 'AI 识别失败，可直接手动拖拽框选。');
      } finally {
        detecting = false;
        renderDialogState();
      }
    });

    confirmBtn?.addEventListener('click', async () => {
      if (!sourceReadId || detecting || cropping) return;
      let payload;
      try {
        payload = buildCropBatchPayload(regions, currentPage);
      } catch (err) {
        setReadout(err.message);
        return;
      }
      cropping = true;
      setReadout(`正在按原始分辨率无损批量裁切 ${payload.items.length} 个零件…`);
      renderDialogState();
      try {
        const resp = await ctx.post(
          `/api/workbench/drawing-reads/${encodeURIComponent(sourceReadId)}/crop-batch`,
          payload,
          {'X-AIMR-Drawing': '1'},
        );
        if (resp.status !== 200 || !Array.isArray(resp.data?.items)) {
          throw new Error(typeof resp.data?.detail === 'string' ? resp.data.detail : '批量裁切失败。');
        }
        revokePreviewUrls();
        queue = createQueueItems(resp.data);
        closeDialog();
        if (queueStatusEl) {
          queueStatusEl.textContent = `已无损拆分 ${queue.length} 个独立零件：点击「▶ 一键批量全自动建模」即可顺序建完并自动加入装配清单！`;
        }
        renderQueue();
      } catch (err) {
        setReadout(err?.message || '批量裁切失败，请重试。');
      } finally {
        cropping = false;
        renderDialogState();
      }
    });

    runBtn?.addEventListener('click', () => runQueue());
    stopBtn?.addEventListener('click', () => {
      queueStopRequested = true;
      if (queueStatusEl) queueStatusEl.textContent = '已请求停止，将在当前零件步骤结束后安全暂停…';
      renderQueue();
    });
    assembleBtn?.addEventListener('click', () => {
      const staged = toStagedAssemblyItems(queue);
      if (!staged.length) return;
      ctx.openAssembly?.(staged, sourceReadId || ctx.getSourceReadId?.() || null);
    });
    byId('workshopBatchReopenBtn')?.addEventListener('click', () => {
      const targetReadId = sourceReadId || ctx.getSourceReadId?.();
      if (targetReadId) openDialog(targetReadId, currentPage);
    });
    byId('workshopBatchClearBtn')?.addEventListener('click', () => {
      if (queueRunning) return;
      revokePreviewUrls();
      queue = [];
      renderQueue();
    });

    return {
      openDialog,
      renderQueue,
      clearAll() {
        if (queueRunning) return;
        revokePreviewUrls();
        regions = [];
        queue = [];
        selectedId = null;
        renderQueue();
      },
      isRunning: () => queueRunning,
      getQueue: () => queue.slice(),
    };
  }

  const api = {
    MAX_BATCH_ITEMS,
    BOX_COLORS,
    boxIoU,
    normalizeBox,
    clampQuantity,
    normalizeRegion,
    mergeDetectedRegions,
    detectCotsShortcut,
    groupRegionsByPart,
    buildCropBatchPayload,
    createQueueItems,
    buildPartPrompt,
    isBuiltSolidReady,
    planningBlock,
    toStagedAssemblyItems,
    queueSummary,
    mount,
  };
  if (typeof module !== 'undefined') module.exports = api;
  if (typeof window !== 'undefined') window.workbenchBatchParts = api;
})();
