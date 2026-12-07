// Render the actual component with a small hook harness; no browser or live requests.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');
const states = [];
let cursor = 0;
const hooks = {
  useState(initial) {
    const index = cursor++;
    if (!(index in states)) states[index] = initial;
    return [states[index], value => { states[index] = typeof value === 'function' ? value(states[index]) : value; }];
  },
  useEffect() {},
  useMemo: callback => callback(),
};
const Card = () => null, Button = () => null, AccountAvatar = () => null, EmptyList = () => null;
const exportsObject = {};
const source = ts.transpileModule(fs.readFileSync('components/views/groups.tsx', 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
}).outputText;
vm.runInNewContext(source, {
  exports: exportsObject,
  require(name) {
    if (name === 'react') return hooks;
    if (name === 'react/jsx-runtime') return require(name);
    if (name === 'lucide-react') return new Proxy({}, { get: () => () => null });
    if (name === '@/lib/cn') return { cn: (...args) => args.filter(Boolean).join(' ') };
    if (name === '../ui/card') return { Card };
    if (name === '../ui/button') return { Button };
    if (name === './shared') return { AccountAvatar, EmptyList, AccountStatus: () => null };
    throw new Error('Unexpected dependency: ' + name);
  },
});
const groups = [
  { id: 'a', name: 'A组', systemType: 'default' },
  { id: 'b', name: 'B组' },
  { id: 'empty', name: '空组' },
  { id: 'offline', name: '掉线组', systemType: 'offline' },
].map(group => ({ folder: 'video', profileRoot: 'profiles', filePattern: '*.mp4', recursive: false, ...group }));
const account = (id, groupId, status = 'online') => ({ id, name: id, handle: id, groupId, status });
const props = { groups, accounts: [account('a1', 'a'), account('a2', 'a'), account('b1', 'b'), account('off1', 'offline', 'offline')],
  onSaveGroup: async () => true, onDeleteGroup: async () => true,
  onAssign: async (ids, groupId) => { assignments.push({ ids: Array.from(ids), groupId }); return true; } };
const assignments = [];
const render = () => { cursor = 0; return exportsObject.GroupsView(props); };
function nodes(node) {
  if (Array.isArray(node)) return node.flatMap(nodes);
  if (!node || typeof node !== 'object') return [];
  return [node, ...nodes(node.props?.children)];
}
const text = node => Array.isArray(node) ? node.map(text).join('') : typeof node === 'object' && node ? text(node.props?.children) : typeof node === 'string' || typeof node === 'number' ? String(node) : '';
const dialog = tree => nodes(tree).find(node => node.props?.role === 'dialog');
function open(index) {
  const card = nodes(render()).filter(node => node.type === Card)[index];
  nodes(card).find(node => node.type === 'button' && text(node).startsWith('调整账号')).props.onClick();
  return dialog(render());
}
const shown = node => nodes(node).filter(n => n.type === AccountAvatar).map(n => n.props.account.id);
const close = node => nodes(node).find(n => n.props?.['aria-label'] === '关闭').props.onClick();
(async () => {
  let modal = open(0);
  assert.deepEqual(shown(modal), ['a1', 'a2']);
  const search = nodes(modal).find(n => n.props?.placeholder === '搜索本组账号');
  search.props.onChange({ target: { value: 'b1' } });
  assert.deepEqual(shown(dialog(render())), []);
  search.props.onChange({ target: { value: '' } });
  nodes(dialog(render())).find(n => n.props?.type === 'checkbox').props.onChange();
  close(dialog(render()));
  modal = open(1);
  assert.deepEqual(shown(modal), ['b1']);
  assert.ok(nodes(modal).filter(n => n.props?.type === 'checkbox').every(n => !n.props.checked));
  assert.ok(!nodes(modal).some(n => n.type === Button && text(n) === '移入 B组'));
  nodes(modal).find(n => n.props?.type === 'checkbox').props.onChange();
  await nodes(dialog(render())).find(n => n.type === Button && text(n) === '移入 A组').props.onClick();
  assert.deepEqual(assignments, [{ ids: ['b1'], groupId: 'a' }]);
  assert.equal(dialog(render()), undefined);
  modal = open(2);
  assert.deepEqual(shown(modal), []);
  assert.ok(nodes(modal).some(n => n.type === EmptyList && n.props.title === '本组暂无账号'));
  close(modal);
  modal = open(3);
  assert.deepEqual(shown(modal), ['off1']);
  assert.ok(nodes(modal).find(n => n.props?.type === 'checkbox').props.disabled);
  close(modal);
  modal = open(0);
  nodes(modal).find(n => n.props?.type === 'checkbox').props.onChange();
  props.accounts = props.accounts.map(a => a.id === 'a1' ? { ...a, groupId: 'b' } : a);
  modal = dialog(render());
  assert.deepEqual(shown(modal), ['a2']);
  const move = nodes(modal).find(n => n.type === Button && text(n) === '移入 B组');
  assert.equal(move.props.disabled, true);
  await move.props.onClick();
  assert.equal(assignments.length, 1);
  console.log('PASS group-only list/search, cleared selection, destination filtering, empty/offline groups and stale membership guard');
})().catch(error => { console.error(error); process.exitCode = 1; });
