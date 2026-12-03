const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const html = fs.readFileSync(path.join(__dirname, '..', 'index.html'), 'utf8');
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1].replace(/\ninit\(\);\s*$/, '');

function loadPage(url = 'https://example.com/', prefix = '') {
  const elements = new Map();
  function element(id = '') {
    return {
      children: [], style: {}, textContent: '',
      classList: { add() {}, remove() {} },
      addEventListener() {},
      append(...children) { this.children.push(...children); },
      replaceChildren(...children) { this.children = children; },
      set innerHTML(value) {
        assert.notEqual(id, 'tooltip', 'Tooltip values must never be parsed as HTML');
        this.html = value;
      },
    };
  }
  const document = {
    querySelector: () => ({ content: prefix }),
    createElement: tag => ({ ...element(), tag }),
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, element(id));
      return elements.get(id);
    },
  };
  const context = vm.createContext({
    URL, document, location: new URL(url),
    window: { innerWidth: 1000, innerHeight: 800, addEventListener() {} },
  });
  vm.runInContext(script, context);
  return { context, elements, run: code => vm.runInContext(code, context) };
}

test('API prefix uses local routes on loopback hosts and /consensus elsewhere', () => {
  for (const [url, expected] of [
    ['https://example.com/', '/consensus'],
    ['https://example.com/consensus', '/consensus'],
    ['https://example.com/consensus/', '/consensus'],
    ['https://example.com/consensus?question=test#result', '/consensus'],
    ['https://example.com/nested/index.html', '/consensus'],
    ['http://localhost:5063/', ''],
    ['http://127.0.0.1:5063/', ''],
  ]) {
    assert.equal(loadPage(url).run('API_BASE'), expected);
  }
});

test('API prefix can be overridden, including the origin root', () => {
  assert.equal(loadPage('https://example.com/app/', '/backend/').run('API_BASE'), '/backend');
  assert.equal(loadPage('https://example.com/app/', '/').run('API_BASE'), '');
});

test('question and response markup stay literal tooltip text', () => {
  const page = loadPage();
  const payload = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
  page.context.payload = payload;
  page.run(`
    modelResponses.model = payload;
    showTooltip({clientX: 1, clientY: 1}, {
      id: 'model', name: payload, tier: 'model', status: 'voted', vote: 'agree', confidence: 0.8
    });
  `);
  const children = page.elements.get('tooltip').children;
  assert.equal(children[0].textContent, payload);
  assert.equal(children[3].textContent, payload);
  assert.ok(children.every(child => child.tag === 'div' && child.children.length === 0));
  page.run("showTooltip({clientX: 1, clientY: 1}, {id: 'empty', name: 'next', tier: 'root', status: 'idle'})");
  assert.equal(page.elements.get('tooltip').children.length, 2);
});

test('interim provider rollup preserves ties and ignores errors', () => {
  const page = loadPage();
  page.run(`
    treeData.children = [{id: 'provider', children: [
      {id: 'a', vote: 'agree'}, {id: 'b', vote: 'disagree'}, {id: 'c', vote: 'error'}
    ]}];
    rollUpProviderVote({id: 'b'});
  `);
  assert.equal(page.run('treeData.children[0].vote'), 'tie');
  assert.equal(page.run("normalizeStance('TIE')"), 'tie');
});

test('final ties have an explicit label rather than an agreement verdict', () => {
  const page = loadPage();
  page.run(`
    redraw = () => {};
    showConsensus({consensus: 'TIE', confidence: 0, totals: {AGREE: 3, DISAGREE: 3}});
  `);
  assert.equal(page.elements.get('result-verdict').textContent, 'Tied Vote');
  assert.equal(page.elements.get('result-confidence').textContent, 'no winning stance');
});
