// parse.mjs: parse every ```mermaid block in every Markdown file of a tree with the pinned Mermaid parser
// (CAR-6, plan revision 3, WP3; criterion 2.3). Parsing proves the block is valid Mermaid; it does not prove GitHub
// renders it the same way (the ticket's UAT steps look at the rendering).
//
//   node tools/mermaid-check/parse.mjs [TREE ...]   TREE: a git checkout (its tracked .md files) or a folder
//   node tools/mermaid-check/parse.mjs --self-test  a valid flowchart and sequence diagram parse; a broken block fails
//
// Exit 0 when every block parses, 1 on any parse error (file:line of the block's fence, and the parser's first line),
// 2 on usage. Run by scripts/ci_layout.sh after `npm ci` here (package-lock.json pins mermaid and jsdom).
import { execFileSync } from 'node:child_process';
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { JSDOM } from 'jsdom';

const dom = new JSDOM('<!doctype html><html><body></body></html>');
globalThis.window = dom.window;
globalThis.document = dom.window.document;
// Mermaid sanitises labels with DOMPurify, which needs the DOM's classes as globals, as in a browser.
for (const name of ['Element', 'HTMLElement', 'SVGElement', 'Node', 'DocumentFragment', 'DOMParser', 'NodeFilter']) {
  if (!(name in globalThis)) globalThis[name] = dom.window[name];
}
const { default: mermaid } = await import('mermaid');
mermaid.initialize({ startOnLoad: false });

export function blocks(text) {
  // [{line, source}] for each ```mermaid fence (the line of the opening fence, 1-based).
  const out = [];
  const lines = text.split('\n');
  for (let i = 0; i < lines.length; i++) {
    const open = lines[i].match(/^\s{0,3}(`{3,}|~{3,})\s*mermaid\s*$/);
    if (!open) continue;
    const fence = open[1];
    const body = [];
    let j = i + 1;
    for (; j < lines.length; j++) {
      if (lines[j].trim().startsWith(fence[0].repeat(fence.length)) && lines[j].trim().replace(/[`~]/g, '') === '') break;
      body.push(lines[j]);
    }
    out.push({ line: i + 1, source: body.join('\n') });
    i = j;
  }
  return out;
}

async function parseOne(source) {
  try {
    await mermaid.parse(source);
    return null;
  } catch (e) {
    return String((e && e.message) || e).split('\n')[0];
  }
}

function mdFiles(tree) {
  if (existsSync(join(tree, '.git'))) {
    try {
      const out = execFileSync('git', ['-C', tree, 'ls-files', '-z', '--', '*.md'], { encoding: 'utf8' });
      return out.split('\0').filter(Boolean);
    } catch {
      // not a usable checkout: walk it instead
    }
  }
  const found = [];
  const walk = (dir) => {
    for (const name of readdirSync(dir)) {
      if (name === '.git' || name === 'node_modules') continue;
      const full = join(dir, name);
      const st = statSync(full);
      if (st.isDirectory()) walk(full);
      else if (name.endsWith('.md')) found.push(relative(tree, full));
    }
  };
  walk(tree);
  return found.sort();
}

async function selfTest() {
  const cases = [
    ['flowchart LR\n  A[docs/x.md] --> B[review]', true],
    ['sequenceDiagram\n  A->>B: hi\n  B-->>A: done', true],
    ['flowchart LR\n  A --> ((', false],
  ];
  let bad = 0;
  for (const [src, valid] of cases) {
    const err = await parseOne(src);
    if ((err === null) !== valid) {
      bad++;
      console.log(`self-test: ${JSON.stringify(src)} should ${valid ? 'parse' : 'fail'}: ${err || 'it parsed'}`);
    }
  }
  if (blocks('x\n```mermaid\nflowchart LR\n  A --> B\n```\n').length !== 1) {
    bad++;
    console.log('self-test: the block finder missed a fenced block');
  }
  console.log(bad ? `mermaid self-test: ${bad} failed` : 'mermaid self-test: ok');
  return bad ? 1 : 0;
}

const args = process.argv.slice(2);
if (args.includes('-h') || args.includes('--help')) {
  console.log('usage: node parse.mjs [TREE ...] | --self-test');
  process.exit(0);
}
if (args[0] === '--self-test') process.exit(await selfTest());
let total = 0;
let failed = 0;
for (const tree of args.length ? args : ['.']) {
  if (!existsSync(tree)) {
    console.log(`parse.mjs: ${tree} does not exist`);
    process.exit(2);
  }
  for (const rel of mdFiles(tree)) {
    const text = readFileSync(join(tree, rel), 'utf8');
    for (const b of blocks(text)) {
      total++;
      const err = await parseOne(b.source);
      if (err) {
        failed++;
        console.log(`${rel}:${b.line}: ${err}`);
      }
    }
  }
}
console.log(`mermaid: ${total} block(s) parsed, ${failed} failed`);
process.exit(failed ? 1 : 0);
