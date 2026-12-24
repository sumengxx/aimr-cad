'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..');
const WORKBENCH_DIR = path.join(ROOT, 'web', 'workbench');

function readWorkbench(name) {
  return fs.readFileSync(path.join(WORKBENCH_DIR, name), 'utf8');
}

function extractElementBlock(html, id) {
  const marker = `id="${id}"`;
  const start = html.indexOf(marker);
  assert.notEqual(start, -1, `Expected element ${marker} in index.html`);
  const openTagStart = html.lastIndexOf('<', start);
  const tagMatch = /^<([a-zA-Z0-9-]+)/.exec(html.slice(openTagStart));
  assert.ok(tagMatch, `Unable to parse opening tag for ${marker}`);
  const tag = tagMatch[1];
  const openRe = new RegExp(`<${tag}\\b`, 'g');
  const closeRe = new RegExp(`</${tag}\\s*>`, 'g');
  let depth = 0;
  let pos = openTagStart;
  while (pos < html.length) {
    openRe.lastIndex = pos;
    closeRe.lastIndex = pos;
    const nextOpen = openRe.exec(html);
    const nextClose = closeRe.exec(html);
    if (!nextClose) break;
    if (nextOpen && nextOpen.index < nextClose.index) {
      depth += 1;
      pos = nextOpen.index + nextOpen[0].length;
    } else {
      depth -= 1;
      const end = nextClose.index + nextClose[0].length;
      if (depth === 0) return html.slice(openTagStart, end);
      pos = end;
    }
  }
  assert.fail(`Unclosed <${tag}> element for ${marker}`);
}

test('index.html shows current v4.8.0 sidebar version footer without stale v4.7.0', () => {
  const html = readWorkbench('index.html');
  assert.match(html, /id="sidebarVersionFooter"/);
  assert.ok(html.includes('v4.8.0 · GPL-3.0'), 'Expected v4.8.0 · GPL-3.0 in index.html');
  assert.ok(!html.includes('v4.7.0'), 'Stale v4.7.0 version must not remain in index.html');
});

test('index.html removes internal milestone and level labels from visible UI', () => {
  const html = readWorkbench('index.html');
  for (const forbidden of [
    '等级 1 · M5',
    '等级 2 · M4',
    'v4.0-M2 · SQLite',
    '<small style="opacity:.75">L1</small>',
    '<small style="opacity:.75">L2</small>',
  ]) {
    assert.ok(!html.includes(forbidden), `Forbidden internal label found in index.html: ${forbidden}`);
  }
});

test('home entries are folded cleanly with 4 core cards in the main grid', () => {
  const html = readWorkbench('index.html');
  assert.match(html, /id="homeAdvancedEntriesFold"/);
  assert.match(html, /id="homeProjectsFold"/);

  const taskHome = extractElementBlock(html, 'taskHome');
  const gridMatch = /<div\b[^>]*class="[^"]*\btask-entry-grid\b[^"]*"[^>]*>/.exec(taskHome);
  assert.ok(gridMatch, 'Expected .task-entry-grid inside #taskHome');
  const gridStart = gridMatch.index;
  const openRe = /<div\b/g;
  const closeRe = /<\/div\s*>/g;
  let depth = 0;
  let pos = gridStart;
  let gridHtml = '';
  while (pos < taskHome.length) {
    openRe.lastIndex = pos;
    closeRe.lastIndex = pos;
    const nextOpen = openRe.exec(taskHome);
    const nextClose = closeRe.exec(taskHome);
    if (!nextClose) break;
    if (nextOpen && nextOpen.index < nextClose.index) {
      depth += 1;
      pos = nextOpen.index + nextOpen[0].length;
    } else {
      depth -= 1;
      const end = nextClose.index + nextClose[0].length;
      if (depth === 0) {
        gridHtml = taskHome.slice(gridStart, end);
        break;
      }
      pos = end;
    }
  }
  assert.ok(gridHtml, 'Expected closed .task-entry-grid block inside #taskHome');
  const cards = gridHtml.match(/<button\b[^>]*class="[^"]*\btask-entry\b[^"]*"/g) || [];
  assert.equal(cards.length, 4, `Expected 4 core entry cards in primary .task-entry-grid, found ${cards.length}`);
});

test('3D simulation controls are grouped inside occSimDrawer with all key IDs intact', () => {
  const html = readWorkbench('index.html');
  const drawerHtml = extractElementBlock(html, 'occSimDrawer');
  for (const id of [
    'occLoadDemoAsmBtn',
    'occLoadValveAsmBtn',
    'occLoadMechanismBtn',
    'occRunTopoBtn',
  ]) {
    assert.ok(drawerHtml.includes(`id="${id}"`), `Expected id="${id}" inside #occSimDrawer`);
  }
});

test('environment.js and tasks.js parse cleanly and include friendliness & folding markers', () => {
  const envJs = readWorkbench('environment.js');
  const tasksJs = readWorkbench('tasks.js');

  assert.doesNotThrow(() => new vm.Script(envJs, { filename: 'environment.js' }));
  assert.doesNotThrow(() => new vm.Script(tasksJs, { filename: 'tasks.js' }));

  assert.ok(
    envJs.includes('可选（开源 3D 已就绪）'),
    'environment.js must display friendly optional SolidWorks badge text',
  );
  assert.ok(
    tasksJs.includes('recentTasksToggleBtn'),
    'tasks.js must include recentTasksToggleBtn for collapsing task history',
  );
});
