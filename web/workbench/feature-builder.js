(function () {
  'use strict';

  const TYPES = {
    extrude: ['拉伸', 'F'], cut: ['切除', 'C'], hole: ['打孔', 'H'],
    pattern: ['阵列', 'P'], fillet: ['圆角', 'R'], chamfer: ['倒角', 'CH'],
    revolve: ['旋转体', 'REV'],
    shell: ['抽壳', 'SH'], mirror: ['镜像', 'M'], loft: ['放样', 'LF'], sweep: ['扫描', 'SW'],
    rib: ['加强筋', 'RB'], helix: ['螺旋', 'HX'], angled: ['斜面特征', 'AG'],
  };
  const ADVANCED = {sphere: '球体', cut_sweep: '扫掠切除', cut_revolve: '回转切除', cosmetic_thread: '装饰螺纹'};
  const PLANES = [['front', '前视基准面'], ['top', '上视基准面'], ['right', '右视基准面']];
  const FACES = ['top', 'bottom', 'left', 'right', 'front', 'back'];
  const EDGES = ['top_edges', 'bottom_edges', 'vertical_corners'];
  const PROFILES = {rect: '矩形', circle: '圆形', polygon: '多边形'};
  const HOLES = {simple: '普通孔', counterbore: '圆柱沉孔', countersink: '锥形沉孔', threaded: '螺纹孔'};
  const SPECS = 'M1 M1.2 M1.4 M1.6 M1.8 M2 M2.5 M3 M3.5 M4 M4.5 M5 M6 M7 M8 M10 M12 M14 M16 M18 M20 M22 M24'.split(' ');
  const SIZES = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.8, 1, 1.2, 1.6, 2, 2.5, 3, 4, 5, 6, 8];
  const PROFILE_FIELDS = ['x', 'y', 'w', 'h', 'cx', 'cy', 'r', 'points'];
  const HOLE_FIELDS = ['spec', 'diameter', 'tap_drill', 'thread_diameter', 'cb_diameter', 'cb_depth', 'cs_diameter', 'cs_angle'];
  const isObject = value => Boolean(value && typeof value === 'object' && !Array.isArray(value));
  const pairs = list => list.map(value => [String(value), String(value)]);
  const fresh = () => ({version: '2.0', unit: 'mm', name: '自由零件', features: []});
  const idOf = (feature, index) => String(feature?.id || `F${index + 1}`).trim();
  const sources = f => Array.isArray(f.source) ? f.source : f.source ? [f.source] : [];
  const faceValue = value => isObject(value) ? `${value.target}.${value.kind}` : value;
  const positivePage = page => Number.isInteger(page) && page > 0;

  function readInstruction(text) {
    if (!text.trim()) return {kind: 'empty'};
    let instruction;
    let unsafeNumber = false;
    try {
      instruction = JSON.parse(text, (_key, value) => {
        if (typeof value === 'number' && (!Number.isFinite(value) ||
          (Number.isInteger(value) && !Number.isSafeInteger(value)))) unsafeNumber = true;
        return value;
      });
    } catch {
      return {kind: 'invalid', hint: 'JSON 有语法错误。请在高级 JSON 中修正，原文本已保留。'};
    }
    if (!isObject(instruction)) return {kind: 'invalid', hint: '建模指令须为 JSON 对象。'};
    if (unsafeNumber) {
      return {kind: 'readonly', instruction, hint: '指令含超出浏览器安全精度的数字，请使用原始 JSON 编辑或导出。'};
    }
    if (instruction.version === '2.0' && instruction.unit === 'mm' && Array.isArray(instruction.features)) {
      return {kind: 'v2', instruction};
    }
    const v1 = instruction.version === '1.0' || instruction.version === '1.1' || isObject(instruction.base_feature);
    return {kind: 'readonly', instruction, hint: v1 ? 'Schema v1 指令可在高级 JSON 中编辑。'
      : '积木编辑需要单位为 mm 的 Schema v2 特征树。可在高级 JSON 中修正。'};
  }

  function references(feature) {
    if (!isObject(feature)) return [];
    const ids = [];
    const on = faceValue(feature.on);
    if (typeof on === 'string') ids.push(['on', on.split('.')[0]]);
    const target = feature.op === 'fillet' ? feature.target || 'base.vertical_corners' : feature.target;
    if (['fillet', 'chamfer'].includes(feature.op) && typeof target === 'string') ids.push(['target', target.split('.')[0]]);
    if (feature.op === 'pattern') for (const source of sources(feature)) ids.push(['source', source]);
    if (feature.op === 'shell' && Array.isArray(feature.open_faces)) {
      for (const rf of feature.open_faces) {
        const fv = faceValue(rf);
        if (typeof fv === 'string' && fv.includes('.')) ids.push(['open_faces', fv.split('.')[0]]);
      }
    }
    if (feature.op === 'mirror') {
      const mp = faceValue(feature.mirror_plane);
      if (typeof mp === 'string' && mp.includes('.')) ids.push(['mirror_plane', mp.split('.')[0]]);
      for (const source of sources(feature)) ids.push(['source', source]);
    }
    if (Array.isArray(feature.after)) for (const after of feature.after) ids.push(['after', after]);
    return ids.filter(([, id]) => typeof id === 'string').map(([key, id]) => [key, id.trim()]);
  }

  function referenceIssues(features) {
    const seen = new Set();
    const issues = [];
    features.forEach((feature, index) => {
      const id = idOf(feature, index);
      for (const [key, target] of references(feature)) {
        // The native builder accepts this legacy alias for the first solid.
        if (feature.op === 'fillet' && key === 'target' && target === 'base' && !features.some((f, i) => idOf(f, i) === 'base')) {
          if (features.slice(0, index).some(f => ['extrude', 'revolve', 'sphere', 'loft', 'sweep', 'helix', 'angled'].includes(f?.op))) continue;
        } else if (seen.has(target)) continue;
        issues.push(`${id} 的 ${key} 引用 ${target}，请将被引用特征放在它前面。`);
      }
      seen.add(id);
    });
    return issues;
  }

  function checkOrder(before, after) {
    const previous = new Set(referenceIssues(before));
    const issue = referenceIssues(after).find(message => !previous.has(message));
    if (issue) throw new Error(issue);
  }

  function stabilizeIds(features) {
    features.forEach((feature, index) => {
      if (isObject(feature) && !feature.id) feature.id = idOf(feature, index);
    });
  }

  function nextId(features, op) {
    const prefix = TYPES[op]?.[1] || 'F';
    const used = new Set(features.map(idOf));
    let number = 1;
    while (used.has(prefix + number)) number++;
    return prefix + number;
  }

  function canEdit(feature) {
    if (!isObject(feature) || !Object.hasOwn(TYPES, feature.op)) return false;
    if (['shell', 'mirror', 'loft', 'rib', 'helix'].includes(feature.op)) return true;
    if (!['extrude', 'cut', 'revolve', 'sweep', 'angled'].includes(feature.op)) return true;
    const choices = feature.op === 'revolve' ? ['rect', 'polygon'] : Object.keys(PROFILES);
    return isObject(feature.profile) && choices.includes(feature.profile.type);
  }

  function profileCenter(profile) {
    if (profile?.type === 'circle') return [Number(profile.cx) || 0, Number(profile.cy) || 0];
    if (profile?.type === 'rect') return [
      (Number(profile.x) || 0) + (Number(profile.w) || 0) / 2,
      (Number(profile.y) || 0) + (Number(profile.h) || 0) / 2,
    ];
    return [0, 0];
  }

  function addFeature(features, op) {
    if (!Object.hasOwn(TYPES, op)) throw new Error('该特征暂不支持用积木创建。');
    const id = nextId(features, op);
    const base = features.map((feature, i) => ({feature, id: idOf(feature, i)}))
      .findLast(({feature}) => feature?.op === 'extrude');
    const placement = base ? {on: base.id + '.top'} : {plane: 'front'};
    const [x, y] = profileCenter(base?.feature.profile);
    const rect = (x, y, w, h) => ({type: 'rect', x, y, w, h});
    let fields;
    switch (op) {
      case 'extrude':
        fields = {...placement, profile: base ? rect(x - 10, y - 8, 20, 16) : rect(0, 0, 60, 40), depth: 8, merge: true};
        break;
      case 'cut':
        fields = {...placement, profile: {type: 'circle', cx: x, cy: y, r: 4}, through: true};
        break;
      case 'hole':
        fields = {...placement, type: 'simple', spec: 'M6', positions: [[x, y]], through: true};
        break;
      case 'pattern': {
        if (!features.length) throw new Error('请先添加可用于阵列的种子特征。');
        const lastSeed = features.findLastIndex(f => ['cut', 'hole'].includes(f?.op));
        const seed = lastSeed === -1 ? features.length - 1 : lastSeed;
        fields = {type: 'linear', source: [idOf(features[seed], seed)], count: 2, direction: 'x', spacing: 16};
        break;
      }
      case 'fillet':
      case 'chamfer':
        if (!base) throw new Error('请先添加一个拉伸特征，作为边线目标。');
        fields = op === 'fillet' ? {target: base.id + '.vertical_corners', radius: 2}
          : {target: base.id + '.top_edges', distance: 1, angle: 45};
        break;
      case 'revolve':
        fields = {plane: 'front', profile: rect(0, 2, 24, 8), axis: 'x', angle: 360, merge: true};
        break;
      case 'shell': {
        const body = features.map((feature, i) => ({feature, id: idOf(feature, i)}))
          .findLast(({feature}) => ['extrude', 'loft'].includes(feature?.op));
        if (!body) throw new Error('请先添加一个拉伸或放样基体特征，再添加抽壳。');
        fields = {thickness: 3, open_faces: [body.id + '.top'], outward: false};
        break;
      }
      case 'mirror':
        if (!features.length) throw new Error('请先添加至少一个特征，再添加镜像。');
        fields = {mirror_plane: 'right', plane_offset: 0, mirror_body: true, source: [], merge: true};
        break;
      case 'loft':
        fields = {
          plane: 'front',
          sections: [
            {offset: 0, profile: rect(-25, -25, 50, 50)},
            {offset: 50, profile: {type: 'circle', cx: 0, cy: 0, r: 16}},
          ],
          wall_thickness: null,
          merge: !features.length ? false : true,
        };
        break;
      case 'sweep':
        fields = {
          plane: 'front',
          profile: {type: 'circle', cx: 0, cy: 0, r: 8},
          path: {
            start: [0, 0, 0],
            segments: [
              {type: 'line', to: [0, 0, 30]},
              {type: 'arc', mid: [8.7868, 0, 51.2132], to: [30, 0, 60]},
              {type: 'line', to: [60, 0, 60]},
            ],
          },
          wall_thickness: null,
          merge: !features.length ? false : true,
        };
        break;
      case 'rib':
        if (!features.length) throw new Error('请先添加至少一个主体特征（如 L 形壁面），再添加加强筋。');
        fields = {
          plane: 'front',
          start_offset: 15,
          points: [[12, 42], [48, 12]],
          thickness: 6,
          side: 'both',
          direction: 'parallel',
          flip_material: null,
          draft_angle: 0,
        };
        break;
      case 'helix':
        fields = {
          mode: 'add',
          plane: 'front',
          start_offset: 0,
          cx: 0,
          cy: 0,
          diameter: 20,
          pitch: 6,
          revolutions: 5,
          clockwise: true,
          reverse: false,
          start_angle: 0,
          taper_angle: 0,
          section: {type: 'circle', diameter: 2.5},
          merge: !features.length ? false : true,
        };
        break;
      case 'angled':
        fields = {
          mode: 'extrude',
          base_plane: 'front',
          plane_offset: 0,
          tilt_axis: 'x',
          tilt_angle: 30,
          profile: rect(-15, -10, 30, 20),
          depth: 12,
          reverse: false,
          merge: !features.length ? false : true,
          draft_angle: 0,
        };
        break;
    }
    const feature = {id, op, ...fields};
    features.push(feature);
    return feature;
  }

  function createStore(input) {
    function mutate(edit) {
      const state = readInstruction(input.value);
      if (!['empty', 'v2'].includes(state.kind)) throw new Error(state.hint);
      const draft = state.instruction || fresh();
      const result = edit(draft);
      input.value = JSON.stringify(draft, null, 2);
      return result;
    }
    return {
      read: () => readInstruction(input.value),
      add: op => mutate(draft => addFeature(draft.features, op).id),
      name: name => mutate(draft => { draft.name = name; }),
      edit: (index, change) => mutate(({features}) => {
        if (!canEdit(features[index])) throw new Error('请在高级 JSON 中编辑这个特征。');
        change(features[index]);
      }),
      copy: index => mutate(({features}) => {
        stabilizeIds(features);
        const original = features[index];
        if (!isObject(original)) throw new Error('请先在高级 JSON 中修正该特征。');
        const copy = {...structuredClone(original), id: nextId(features, original.op)};
        const reordered = features.toSpliced(index + 1, 0, copy);
        checkOrder(features, reordered);
        features.splice(index + 1, 0, copy);
        return copy.id;
      }),
      remove: index => mutate(({features}) => {
        stabilizeIds(features);
        const reordered = features.toSpliced(index, 1);
        checkOrder(features, reordered);
        features.splice(index, 1);
      }),
      move: (index, direction) => mutate(({features}) => {
        const target = index + direction;
        if (index < 0 || index >= features.length || target < 0 || target >= features.length) return;
        stabilizeIds(features);
        const swapped = features.slice();
        [swapped[index], swapped[target]] = [swapped[target], swapped[index]];
        checkOrder(features, swapped);
        [features[index], features[target]] = [features[target], features[index]];
      }),
      importText: value => {
        const parsed = readInstruction(value);
        if (!parsed.instruction) throw new Error(parsed.hint || '请选择含 JSON 对象的文件。');
        input.value = value;
      },
    };
  }

  function drawingPrompt(result, fallback = {}) {
    const annotations = Array.isArray(result.annotations) ? result.annotations : [];
    const rows = annotations.filter(row => typeof row?.mark === 'string' && row.mark.trim());
    const scope = result.scope || fallback.scope || {};
    const pages = [...new Set([...(Array.isArray(scope.pages) ? scope.pages : []), ...rows.map(row => row.page)]
      .filter(positivePage))].sort((a, b) => a - b);
    const number = scope.part_number || result.part_number || fallback.partNumber;
    const name = result.part_name || (result.label !== '需复核图纸' && result.label)
      || result.drawing || fallback.drawing;
    const source = result.drawing || fallback.drawing;
    return [
      '请根据已读取的工程图标注重建零件。只使用经核对的标注，不猜测未标注尺寸、形状或单位；缺项写入 review_reasons。',
      name && `零件名称：${name}`, number && `零件编号：${number}`,
      source && source !== name && `原图：${source}`,
      pages.length ? `来源页码：${pages.map(page => `第 ${page} 页`).join('、')}` : '',
      result.unit === 'mm' ? '读图单位：mm（请与原图核对）。' : '图纸通用单位待确认。',
      rows.length ? '原始标注摘要：' : '目前没有可带入的原始尺寸标注，请先补充原图信息。',
      ...rows.map(row => {
        const location = [positivePage(row.page) ? `第 ${row.page} 页` : '', row.view].filter(Boolean).join(' · ');
        return `- ${row.label || '尺寸'}：${row.mark}${location ? `（${location}）` : ''}`;
      }),
      ...(Array.isArray(result.blockers) && result.blockers.length ? ['待核事项：', ...result.blockers.map(note => `- ${note}`)] : []),
    ].filter(Boolean).join('\n');
  }

  function init(document) {
    const byId = id => document.getElementById(id);
    const input = byId('instr');
    const tree = byId('featureTree');
    if (!input || !tree) return;
    const store = createStore(input);
    const name = byId('featurePartName');
    const tiles = [...byId('featureTiles').querySelectorAll('button')];
    const importButton = byId('featureImport');
    const exportButton = byId('featureExport');
    const file = byId('featureImportFile');
    let busy = false;
    let partial = false;

    function element(tag, text = '', className) {
      const node = document.createElement(tag);
      if (text !== '') node.textContent = text;
      if (className) node.className = className;
      return node;
    }
    function button(label, action, disabled = false) {
      const control = element('button', label, 'button');
      control.type = 'button';
      control.disabled = disabled;
      control.addEventListener('click', action);
      return control;
    }
    function hint(message) {
      if (byId('featureEditorHint').textContent !== message) byId('featureEditorHint').textContent = message;
    }
    function emit() {
      input.dispatchEvent(new Event('input', {bubbles: true}));
    }
    function run(action, {field = false, open = false, focusIndex, focusLabel} = {}) {
      if (busy) return;
      const active = document.activeElement;
      const activeCard = active?.closest('[data-feature-id]');
      const activeField = active?.dataset.featureField;
      try {
        const result = action();
        partial = field;
        emit();
        if (open) {
          const card = [...tree.children].find(el => el.dataset.featureId === result);
          const details = card?.querySelector('details');
          if (details) details.open = true;
          (details?.querySelector('summary') || card?.querySelector('button:not(:disabled)'))?.focus();
        } else if (focusIndex != null) {
          const controls = [...(tree.children[focusIndex]?.querySelectorAll('button:not(:disabled)') || [])];
          (controls.find(control => control.textContent === focusLabel) || controls[0] || tiles[0]).focus();
        } else if (!field && activeField && activeCard) {
          const card = [...tree.children].find(el => el.dataset.featureId === activeCard.dataset.featureId);
          [...(card?.querySelectorAll('[data-feature-field]') || [])]
            .find(control => control.dataset.featureField === activeField)?.focus();
        }
      } catch (error) {
        hint(error.message);
      } finally {
        partial = false;
      }
    }
    function select(label, choices, value, change) {
      const control = element('select');
      control.dataset.featureField = label;
      if (!choices.some(([option]) => option === value)) choices = [[value, value || '请选择'], ...choices];
      for (const [option, title] of choices) {
        const node = element('option', title);
        node.value = option;
        control.append(node);
      }
      control.value = value;
      control.addEventListener('change', () => change(control.value));
      const wrapper = element('label', label);
      wrapper.append(control);
      return wrapper;
    }
    function numeric(label, value, change, {integer = false, series = false} = {}) {
      const control = element('input');
      control.type = 'number';
      control.step = integer ? '1' : 'any';
      control.value = value ?? '';
      if (series) control.setAttribute('list', 'featureStandardSizes');
      control.addEventListener('input', () => {
        if (control.validity.badInput) return;
        change(control.value === '' ? null : control.valueAsNumber);
      });
      const wrapper = element('label', label);
      wrapper.append(control);
      return wrapper;
    }
    function checkbox(label, value, change) {
      const control = element('input');
      control.type = 'checkbox';
      control.dataset.featureField = label;
      control.checked = Boolean(value);
      control.addEventListener('change', () => change(control.checked));
      const wrapper = element('label', '', 'feature-check');
      wrapper.append(control, label);
      return wrapper;
    }
    function group(label) {
      const fields = element('fieldset', '', 'feature-fieldset');
      fields.append(element('legend', label));
      return fields;
    }
    function pair(label, point, change) {
      const row = element('div', '', 'feature-point');
      row.append(...['X', 'Y'].map((axis, i) => numeric(`${label} ${axis}`, point?.[i], value => {
        const next = Array.isArray(point) ? point.slice() : [0, 0];
        next[i] = value;
        point = next;
        change(next);
      })));
      return row;
    }
    function pointRows(label, values, min, change) {
      const points = Array.isArray(values) ? values.map(point => Array.isArray(point) ? point.slice() : point) : [];
      const fields = group(label);
      points.forEach((point, i) => {
        const row = pair(String(i + 1), point, next => {
          points[i] = next;
          change(points, true);
        });
        row.append(button('删除坐标', () => change(points.toSpliced(i, 1), false), points.length <= min));
        fields.append(row);
      });
      fields.append(button('添加坐标', () => {
        const last = points.at(-1);
        change([...points, [(Number(last?.[0]) || 0) + (points.length ? 10 : 0), Number(last?.[1]) || 0]], false);
      }));
      return fields;
    }

    function form(feature, index, preceding) {
      const fields = element('fieldset', '', 'feature-fields');
      fields.disabled = busy;
      const append = (...items) => fields.append(...items);
      function edit(change, field = false) {
        run(() => store.edit(index, change), {field});
      }
      function number(key, label, fallback, options) {
        append(numeric(label, feature[key] ?? fallback, value => edit(f => {
          if (options?.optional && value === null) delete f[key];
          else f[key] = value;
        }, true), options));
      }
      const extrusions = preceding.filter(({feature}) => feature?.op === 'extrude');
      if (['extrude', 'cut', 'hole', 'revolve'].includes(feature.op)) {
        const location = feature.on ? 'on:' + faceValue(feature.on) : (feature.plane || 'front');
        const faces = extrusions.flatMap(({id}) => FACES.map(face => [`on:${id}.${face}`, `${id}.${face}`]));
        append(select('定位', [...PLANES, ...faces], location, value => edit(f => {
          if (value.startsWith('on:')) {
            const ref = value.slice(3);
            const separator = ref.lastIndexOf('.');
            f.on = isObject(f.on) ? {...f.on, target: ref.slice(0, separator), kind: ref.slice(separator + 1)} : ref;
            delete f.plane;
            delete f.start_offset;
          } else {
            f.plane = value;
            delete f.on;
          }
        })));
        if (!feature.on && feature.op !== 'revolve') number('start_offset', '起始偏置 mm', 0);
      }
      if (['extrude', 'cut', 'revolve'].includes(feature.op)) {
        const p = feature.profile;
        const shapes = Object.entries(PROFILES).filter(([type]) => type !== 'circle' || feature.op !== 'revolve');
        append(select('轮廓', shapes, p.type, type => edit(f => {
          const [x, y] = profileCenter(f.profile);
          for (const key of PROFILE_FIELDS) delete f.profile[key];
          const shape = type === 'rect'
            ? {x: x - 10, y: f.op === 'revolve' ? Math.max(2, y - 8) : y - 8, w: 20, h: 16}
            : type === 'circle' ? {cx: x, cy: y, r: 8}
            : {points: [[x, y], [x + 20, y], [x + 20, y + 16], [x, y + 16]]};
          Object.assign(f.profile, shape, {type});
        })));
        if (p.type === 'polygon') {
          append(pointRows('多边形坐标（按轮廓顺序，首尾无需重复）', p.points, 3,
            (points, field) => edit(f => { f.profile.points = points; }, field)));
        } else {
          const dimensions = p.type === 'rect' ? [['x', '起点 X'], ['y', '起点 Y'], ['w', '宽度'], ['h', '高度']]
            : [['cx', '圆心 X'], ['cy', '圆心 Y'], ['r', '半径']];
          for (const [key, label] of dimensions) {
            append(numeric(label + ' mm', p[key], value => edit(f => { f.profile[key] = value; }, true)));
          }
        }
      }
      if (['cut', 'hole'].includes(feature.op)) {
        const through = Boolean(feature.through ?? feature.through_all);
        append(checkbox('贯穿', through, checked => edit(f => {
          f.through = checked;
          if (Object.hasOwn(f, 'through_all')) f.through_all = checked;
          if (!checked && f.depth == null) f.depth = 4;
        })));
        if (!through) number('depth', '深度 mm');
      }
      if (feature.op === 'extrude') {
        number('depth', '拉伸深度 mm');
        number('draft_angle', '拔模角 °（可空）', undefined, {optional: true});
      }
      if (['extrude', 'revolve'].includes(feature.op)) {
        append(checkbox('合并实体', feature.merge ?? true, value => edit(f => { f.merge = value; }, true)));
      }
      if (feature.op === 'hole') {
        const type = feature.type || 'simple';
        append(select('孔类型', Object.entries(HOLES), type, newType => edit(f => {
          for (const key of HOLE_FIELDS) delete f[key];
          f.type = newType;
          if (newType === 'threaded' || newType === 'simple') f.spec = 'M6';
          else f.diameter = 6.6;
          if (newType === 'counterbore') Object.assign(f, {cb_diameter: 11, cb_depth: 3});
          if (newType === 'countersink') Object.assign(f, {cs_diameter: 12, cs_angle: 90});
        })));
        if (type === 'simple' || type === 'threaded') {
          const explicit = type === 'threaded' ? (feature.tap_drill ?? feature.diameter) != null : !feature.spec;
          append(select('规格', [['', type === 'threaded' ? '显式底孔与螺纹大径' : '显式孔径'], ...pairs(SPECS)],
            explicit ? '' : feature.spec || '', value => edit(f => {
              if (value) {
                f.spec = value;
                delete f.diameter;
                delete f.tap_drill;
                delete f.thread_diameter;
              } else {
                delete f.spec;
                if (type === 'simple') f.diameter ??= 6.6;
                else {
                  f.tap_drill ??= f.diameter ?? 5;
                  f.thread_diameter ??= 6;
                  delete f.diameter;
                }
              }
            })));
          if (type === 'threaded' && explicit) {
            number('tap_drill', '底孔直径 mm', feature.diameter);
            number('thread_diameter', '螺纹大径 mm', feature.nominal_diameter);
            if (feature.spec) append(element('small', `保留原螺纹标注 ${feature.spec}`));
          } else if (type === 'simple' && (explicit || feature.diameter != null)) {
            number('diameter', explicit ? '孔径 mm' : '显式孔径覆盖值 mm（可空）',
              undefined, {optional: !explicit});
          }
        } else {
          number('diameter', '孔径 mm');
          if (type === 'counterbore') {
            number('cb_diameter', '沉孔直径 mm');
            number('cb_depth', '沉孔深度 mm');
          } else if (type === 'countersink') {
            number('cs_diameter', '沉头直径 mm');
            number('cs_angle', '沉头角 °', 90);
          }
        }
        append(pointRows('孔位坐标', feature.positions, 1,
          (points, field) => edit(f => { f.positions = points; }, field)));
      }
      if (feature.op === 'pattern') {
        const type = feature.type || 'linear';
        append(select('阵列方式', [['linear', '线性'], ['circular', '圆周']], type, value => edit(f => {
          f.type = value;
          if (value === 'linear') {
            f.direction ??= 'x';
            f.spacing ??= 16;
          }
        })));
        if (type === 'linear') {
          const direction = feature.direction || 'x';
          const value = Array.isArray(direction) ? 'vector' : direction;
          const choices = [...pairs(['x', 'y', 'z'])];
          if (value === 'vector') choices.push(['vector', `保留方向向量 [${direction.join(', ')}]`]);
          append(select('方向', choices, value, selected => edit(f => { f.direction = selected; })));
          number('spacing', '间距 mm');
        } else {
          append(pair('圆心', feature.center || [0, 0], point => edit(f => { f.center = point; }, true)));
          number('angle', '阵列角 °', 360);
        }
        number('count', '数量', undefined, {integer: true});
        const selected = sources(feature);
        const seeds = group('种子特征');
        const ids = [...new Set([...preceding.map(row => row.id), ...selected])];
        for (const id of ids) {
          seeds.append(checkbox(id, selected.includes(id), checked => edit(f => {
            const current = sources(f);
            f.source = checked ? [...new Set([...current, id])] : current.filter(seed => seed !== id);
          }, true)));
        }
        if (!ids.length) seeds.append(element('p', '请先添加种子特征。', 'note'));
        append(seeds);
      }
      if (['fillet', 'chamfer'].includes(feature.op)) {
        const endings = feature.op === 'fillet' ? ['vertical_corners'] : EDGES;
        const choices = extrusions.flatMap(({id}) => endings.map(edge => `${id}.${edge}`));
        append(select('边线目标', pairs(choices), feature.target || (feature.op === 'fillet' ? 'base.vertical_corners' : ''),
          value => edit(f => { f.target = value; }, true)));
        if (feature.op === 'fillet') number('radius', '半径 mm（可选推荐值）', undefined, {series: true});
        else {
          number('distance', '倒角距离 mm（可选推荐值）', undefined, {series: true});
          number('angle', '倒角角度 °', 45);
        }
      }
      if (feature.op === 'revolve') {
        const axis = feature.axis || 'x';
        const mode = typeof axis === 'string' ? axis : axis.kind || 'points';
        append(select('回转轴线', [['x', 'X 轴'], ['y', 'Y 轴'], ['points', '两点定义']], mode, value => edit(f => {
          if (value === 'points') {
            const extra = isObject(f.axis) ? {...f.axis} : {};
            delete extra.kind;
            f.axis = {...extra, from: [0, 0], to: [24, 0]};
          } else if (isObject(f.axis)) {
            delete f.axis.from;
            delete f.axis.to;
            f.axis.kind = value;
          } else f.axis = value;
        })));
        if (mode === 'points') {
          for (const [key, label] of [['from', '起点'], ['to', '终点']]) {
            append(pair(label, axis[key], point => edit(f => { f.axis[key] = point; }, true)));
          }
        }
        number('angle', '回转角 °', 360);
      }
      if (feature.op === 'shell') {
        number('thickness', '抽壳壁厚 mm', 3);
        append(checkbox('向外抽壳', Boolean(feature.outward), value => edit(f => { f.outward = value; }, true)));
        const faceBodies = preceding.filter(row => ['extrude', 'loft'].includes(row.feature?.op));
        const curFaces = Array.isArray(feature.open_faces) ? feature.open_faces.map(faceValue).filter(Boolean) : [];
        const faceGroup = group('开口移除面（留空为封闭空腔）');
        const allChoices = [...new Set([
          ...faceBodies.flatMap(({id}) => ['top', 'bottom', 'front', 'back', 'left', 'right'].map(k => `${id}.${k}`)),
          ...curFaces,
        ])];
        for (const fref of allChoices) {
          faceGroup.append(checkbox(fref, curFaces.includes(fref), checked => edit(f => {
            const cur = Array.isArray(f.open_faces) ? f.open_faces.map(faceValue).filter(Boolean) : [];
            f.open_faces = checked ? [...new Set([...cur, fref])] : cur.filter(x => x !== fref);
          }, true)));
        }
        if (!allChoices.length) faceGroup.append(element('p', '请先添加基体特征以选择开口面。', 'note'));
        append(faceGroup);
      }
      if (feature.op === 'mirror') {
        const curPlane = faceValue(feature.mirror_plane) || 'right';
        const planeChoices = [...PLANES, ...extrusions.flatMap(({id}) => FACES.map(k => [`${id}.${k}`, `${id}.${k}`]))];
        append(select('镜像基准面', planeChoices, curPlane, value => edit(f => {
          f.mirror_plane = value;
          if (value.includes('.')) f.plane_offset = 0;
        })));
        if (!curPlane.includes('.')) number('plane_offset', '基准面偏置 mm', 0);
        const mirrorBody = Boolean(feature.mirror_body);
        append(checkbox('镜像整实体（mirror_body）', mirrorBody, checked => edit(f => { f.mirror_body = checked; })));
        append(checkbox('合并实体', feature.merge ?? true, value => edit(f => { f.merge = value; }, true)));
        if (!mirrorBody) {
          const selected = sources(feature);
          const seeds = group('要镜像的特征（source）');
          const ids = [...new Set([...preceding.map(row => row.id), ...selected])];
          for (const id of ids) {
            seeds.append(checkbox(id, selected.includes(id), checked => edit(f => {
              const cur = sources(f);
              f.source = checked ? [...new Set([...cur, id])] : cur.filter(x => x !== id);
            }, true)));
          }
          if (!ids.length) seeds.append(element('p', '请先添加源特征。', 'note'));
          append(seeds);
        }
      }
      if (feature.op === 'loft') {
        append(select('基准面', PLANES, feature.plane || 'front', value => edit(f => { f.plane = value; })));
        number('wall_thickness', '薄壁厚度 mm（可空为实心）', undefined, {optional: true});
        append(checkbox('合并实体', feature.merge ?? true, value => edit(f => { f.merge = value; }, true)));
        const secs = Array.isArray(feature.sections) ? feature.sections : [];
        secs.forEach((sec, sIdx) => {
          const secGroup = group(`截面 ${sIdx + 1}（偏置 ${sec.offset ?? 0} mm · ${PROFILES[sec.profile?.type] || sec.profile?.type || '轮廓'}）`);
          secGroup.append(numeric('偏置 mm', sec.offset ?? 0, val => edit(f => { f.sections[sIdx].offset = val; }, true)));
          if (sec.profile?.type === 'rect') {
            for (const [k, lb] of [['x', 'X'], ['y', 'Y'], ['w', '宽'], ['h', '高']]) {
              secGroup.append(numeric(lb + ' mm', sec.profile[k], val => edit(f => { f.sections[sIdx].profile[k] = val; }, true)));
            }
          } else if (sec.profile?.type === 'circle') {
            for (const [k, lb] of [['cx', '圆心 X'], ['cy', '圆心 Y'], ['r', '半径']]) {
              secGroup.append(numeric(lb + ' mm', sec.profile[k], val => edit(f => { f.sections[sIdx].profile[k] = val; }, true)));
            }
          }
          append(secGroup);
        });
      }
      if (feature.op === 'sweep') {
        append(select('起始基准面', PLANES, feature.plane || 'front', value => edit(f => { f.plane = value; })));
        number('wall_thickness', '薄壁壁厚 mm（可空为实心）', undefined, {optional: true});
        append(checkbox('合并实体', feature.merge ?? true, value => edit(f => { f.merge = value; }, true)));
        if (feature.profile?.type === 'circle') {
          append(numeric('截面半径 mm', feature.profile.r, val => edit(f => { f.profile.r = val; }, true)));
        } else if (feature.profile?.type === 'rect') {
          append(numeric('截面宽 mm', feature.profile.w, val => edit(f => { f.profile.w = val; }, true)));
          append(numeric('截面高 mm', feature.profile.h, val => edit(f => { f.profile.h = val; }, true)));
        }
        append(element('p', `三维引导路径含 ${feature.path?.segments?.length || 0} 段（可在下方高级 JSON 精调三维坐标点）。`, 'note'));
      }
      if (feature.op === 'rib') {
        append(select('草图基准面', PLANES, feature.plane || 'front', value => edit(f => { f.plane = value; })));
        number('start_offset', '基准面偏置 mm', 0);
        number('thickness', '筋厚 mm', 6);
        append(select('厚度分布', [['both', '两侧对称'], ['left', '单侧左'], ['right', '单侧右']], feature.side || 'both',
          value => edit(f => { f.side = value; }, true)));
        append(select('拉伸方向', [['parallel', '平行草图面（三角肋）'], ['normal', '垂直草图面（箱底筋）']], feature.direction || 'parallel',
          value => edit(f => { f.direction = value; }, true)));
        const pts = Array.isArray(feature.points) ? feature.points : [[0, 0], [30, 30]];
        const ptGroup = group('筋轮廓端点（[u, v] mm）');
        pts.forEach((pt, pIdx) => {
          ptGroup.append(pair(`端点 ${pIdx + 1}`, pt, val => edit(f => { f.points[pIdx] = val; }, true)));
        });
        append(ptGroup);
      }
      if (feature.op === 'helix') {
        append(select('模式', [['add', '加料（弹簧 / 凸牙）'], ['cut', '切除（真螺纹槽 / 油槽）']], feature.mode || 'add',
          value => edit(f => { f.mode = value; })));
        append(select('基准面', PLANES, feature.plane || 'front', value => edit(f => { f.plane = value; })));
        number('start_offset', '起始偏置 mm', 0);
        number('diameter', '螺旋基圆直径 mm', 20);
        number('pitch', '螺距 mm', 6);
        number('revolutions', '圈数', 5);
        append(checkbox('右旋（clockwise）', feature.clockwise ?? true, val => edit(f => { f.clockwise = val; }, true)));
        append(checkbox('反向延伸', Boolean(feature.reverse), val => edit(f => { f.reverse = val; }, true)));
        if (feature.section?.type === 'circle') {
          append(numeric('丝径 / 圆槽径 mm', feature.section.diameter, val => edit(f => { f.section.diameter = val; }, true)));
        } else {
          append(element('p', `自定义截面类型：${feature.section?.type || 'polygon'}（可在高级 JSON 调整牙型点）。`, 'note'));
        }
      }
      if (feature.op === 'angled') {
        const bp = feature.base_plane || feature.plane || 'front';
        const axisChoices = bp === 'front' ? [['x', '绕 X 轴'], ['y', '绕 Y 轴']]
          : bp === 'top' ? [['x', '绕 X 轴'], ['z', '绕 Z 轴']] : [['y', '绕 Y 轴'], ['z', '绕 Z 轴']];
        append(select('模式', [['extrude', '斜向拉伸'], ['cut', '斜向切除']], feature.mode || 'extrude',
          value => edit(f => { f.mode = value; })));
        append(select('基准面', PLANES, bp, value => edit(f => {
          f.base_plane = value;
          f.plane = value;
          const valid = value === 'front' ? ['x', 'y'] : value === 'top' ? ['x', 'z'] : ['y', 'z'];
          if (!valid.includes(f.tilt_axis)) f.tilt_axis = valid[0];
        })));
        number('plane_offset', '基准面偏置 mm', 0);
        append(select('旋转轴', axisChoices, feature.tilt_axis || axisChoices[0][0],
          value => edit(f => { f.tilt_axis = value; }, true)));
        number('tilt_angle', '倾斜角度 °', 30);
        if (feature.mode === 'cut') {
          append(checkbox('贯穿切除', Boolean(feature.through), value => edit(f => {
            f.through = value;
            if (value) delete f.depth;
            else f.depth ??= 10;
          })));
        }
        if (!(feature.mode === 'cut' && feature.through)) number('depth', '深度 mm', 12);
        append(checkbox('反向', Boolean(feature.reverse), val => edit(f => { f.reverse = val; }, true)));
        if (feature.profile?.type === 'rect') {
          for (const [k, lb] of [['x', 'X'], ['y', 'Y'], ['w', '宽'], ['h', '高']]) {
            append(numeric(lb + ' mm', feature.profile[k], val => edit(f => { f.profile[k] = val; }, true)));
          }
        } else if (feature.profile?.type === 'circle') {
          for (const [k, lb] of [['cx', '圆心 X'], ['cy', '圆心 Y'], ['r', '半径']]) {
            append(numeric(lb + ' mm', feature.profile[k], val => edit(f => { f.profile[k] = val; }, true)));
          }
        }
      }
      return fields;
    }

    function summary(f) {
      if (!isObject(f)) return '此特征需要在高级 JSON 中修正。';
      const location = faceValue(f.on) || f.target || f.plane ||
        (['extrude', 'cut', 'hole', 'revolve'].includes(f.op) ? 'front' : '');
      const p = f.profile;
      const profile = p?.type === 'rect' ? `${p.w ?? '—'} × ${p.h ?? '—'} mm`
        : p?.type === 'circle' ? `R${p.r ?? '—'} mm`
        : p?.type === 'polygon' ? `${p.points?.length || 0} 个轮廓点` : p?.type === 'path' ? '原生曲线轮廓' : '';
      const dimension = f.op === 'fillet' ? `R${f.radius ?? '—'} mm`
        : f.op === 'chamfer' ? `C${f.distance ?? '—'} mm × ${f.angle ?? 45}°`
        : ['revolve', 'cut_revolve'].includes(f.op) ? `${f.angle ?? 360}°`
        : f.op === 'sphere' ? `Ø${f.diameter ?? '—'} mm`
        : f.op === 'shell' ? `壁厚 ${f.thickness ?? '—'} mm · 开口 ${(f.open_faces || []).map(faceValue).join('、') || '封闭空腔'}`
        : f.op === 'mirror' ? `平面 ${faceValue(f.mirror_plane) || 'right'}${f.plane_offset ? ` (${f.plane_offset}mm)` : ''} · ${f.mirror_body ? '整实体镜像' : '特征 ' + (sources(f).join('、') || '待选')}`
        : f.op === 'loft' ? `${f.sections?.length ?? 0} 个截面放样${f.wall_thickness ? ` · 薄壁 ${f.wall_thickness} mm` : ''}`
        : f.op === 'sweep' ? `${f.path?.segments?.length ?? 0} 段三维扫描${f.wall_thickness ? ` · 空心壁厚 ${f.wall_thickness} mm` : ''}`
        : f.op === 'rib' ? `筋厚 ${f.thickness ?? '—'} mm · ${f.direction === 'normal' ? '垂直草图' : '平行草图'} · ${f.points?.length ?? 0} 点`
        : f.op === 'helix' ? `${f.mode === 'cut' ? '螺旋切除' : '螺旋加料'} Ø${f.diameter ?? '—'} · P${f.pitch ?? '—'} × ${f.revolutions ?? '—'} 圈`
        : f.op === 'angled' ? `${f.mode === 'cut' ? '斜切' : '斜拉伸'} ${f.base_plane || f.plane || 'front'}${f.plane_offset ? `+${f.plane_offset}` : ''} 绕 ${(f.tilt_axis || 'x').toUpperCase()} 轴 ${f.tilt_angle ?? '—'}°`
        : f.op === 'cut_sweep' ? `${f.path?.segments?.length ?? 0} 段三维路径`
        : f.op === 'pattern' ? `${f.count ?? '—'} 项 · 种子 ${sources(f).join('、') || '待选'}`
        : f.op === 'hole' ? `${HOLES[f.type || 'simple'] || f.type} · ${f.positions?.length ?? 0} 个孔位 · ${f.spec || 'Ø' + (f.tap_drill ?? f.diameter ?? '—')}`
        : '';
      const depth = (f.through ?? f.through_all) ? '贯穿' : f.depth != null ? `深 ${f.depth} mm` : '';
      const offset = !f.on && f.start_offset ? `偏置 ${f.start_offset} mm` : '';
      return [location, offset, profile, dimension, depth].filter(Boolean).join(' · ') || '查看高级 JSON';
    }

    function render() {
      const state = store.read();
      const editable = ['empty', 'v2'].includes(state.kind);
      const features = state.kind === 'v2' ? state.instruction.features : [];
      name.readOnly = !editable || busy;
      exportButton.disabled = !state.instruction || busy;
      importButton.disabled = busy;
      for (const item of tiles) item.disabled = !editable || busy;
      if (!partial) name.value = state.instruction?.name || '';
      byId('featureSchema').textContent = !state.instruction || state.kind === 'v2'
        ? 'Schema v2 · 单位 mm'
        : `Schema ${state.instruction.version || 'v1'} · 单位 ${state.instruction.unit || '待核对'}`;
      const issue = referenceIssues(features)[0];
      hint(state.hint || issue || (!features.length ? '可先添加拉伸或旋转体作为基体，也可选用模板。' : ''));
      if (partial) {
        features.forEach((f, i) => { const row = tree.children[i]?.querySelector('[data-feature-summary]'); if (row) row.textContent = summary(f); });
        return;
      }
      const expanded = new Set([...tree.querySelectorAll('li:has(details[open])')].map(card => card.dataset.featureId));
      if (state.kind === 'readonly' && state.instruction) {
        const base = state.instruction.base_feature;
        const card = element('li', '', 'feature-card');
        card.append(element('strong', '原始 JSON · 只读摘要'),
          element('p', [state.instruction.name, base?.feature, base?.profile?.type, base?.depth != null && `深 ${base.depth} mm`,
            base?.holes?.length && `${base.holes.length} 个基体孔`].filter(Boolean).join(' · '), 'feature-card-summary'));
        tree.replaceChildren(card);
        return;
      }
      tree.replaceChildren(...features.map((f, i) => {
        const id = idOf(f, i);
        const card = element('li', '', 'feature-card');
        card.dataset.featureId = id;
        const detail = canEdit(f);
        const heading = element('div', '', 'feature-card-heading');
        heading.append(element('strong', `${i + 1}. ${id} · ${TYPES[f?.op]?.[0] || ADVANCED[f?.op] || f?.op || '未识别特征'}`));
        const actions = element('div', '', 'feature-card-actions');
        actions.append(
          button('上移', () => run(() => store.move(i, -1), {focusIndex: i - 1, focusLabel: '上移'}), busy || i === 0),
          button('下移', () => run(() => store.move(i, 1), {focusIndex: i + 1, focusLabel: '下移'}), busy || i === features.length - 1),
          button('复制', () => run(() => store.copy(i), {open: true}), busy || !isObject(f)),
          button('删除', () => run(() => store.remove(i), {focusIndex: Math.min(i, features.length - 2)}), busy),
        );
        heading.append(actions);
        const description = element('p', summary(f), 'feature-card-summary');
        description.dataset.featureSummary = '';
        card.append(heading, description);
        if (detail) {
          const details = element('details');
          details.open = expanded.has(id);
          details.append(element('summary', '编辑参数'), form(f, i, features.slice(0, i).map((feature, index) => ({feature, id: idOf(feature, index)}))));
          card.append(details);
        } else card.append(element('small', '只读特征 · 可在高级 JSON 中编辑。', 'note'));
        return card;
      }));
    }

    const sizes = element('datalist');
    sizes.id = 'featureStandardSizes';
    for (const size of SIZES) {
      const option = element('option');
      option.value = size;
      sizes.append(option);
    }
    tree.after(sizes);
    for (const tile of tiles) tile.addEventListener('click', () => run(() => store.add(tile.dataset.featureOp), {open: true}));
    input.addEventListener('input', render);
    name.addEventListener('input', () => run(() => store.name(name.value), {field: true}));
    importButton.addEventListener('click', () => file.click());
    file.addEventListener('change', async () => {
      const selected = file.files[0];
      file.value = '';
      if (!selected) return;
      const initial = input.value;
      try {
        const value = await selected.text();
        if (busy || initial !== input.value) {
          hint('特征树已变化。请在当前操作结束后重新选择导入文件。');
          return;
        }
        run(() => store.importText(value));
      } catch { hint('文件无法读取，请重新选择 JSON 文件。'); }
    });
    exportButton.addEventListener('click', () => {
      const state = store.read();
      if (!state.instruction || busy) return;
      const url = URL.createObjectURL(new Blob([input.value], {type: 'application/json'}));
      const link = element('a');
      link.href = url;
      link.download = (String(state.instruction.name || '自由零件').replace(/[^\p{L}\p{N}_.-]+/gu, '_').slice(0, 80) || '自由零件') + '.json';
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
    render();
    return {
      read: store.read,
      setBusy: value => {
        if (busy === value) return;
        busy = value;
        render();
      },
    };
  }

  const api = {readInstruction, referenceIssues, createStore, drawingPrompt, canEdit};
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (typeof document !== 'undefined') window.featureBuilder = {...api, ...init(document)};
})();
