import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import vm from 'node:vm';
const root=new URL('../../',import.meta.url);
test('Python releases cannot select PowerShell or old Linux machines',async()=>{
  const app=await readFile(new URL('dashboard/github-pages/app.js',root),'utf8');
  const helpers=app.slice(app.indexOf('const platformFromOs ='),app.indexOf('function message('));
  const state={devices:[{id:'new',os_type:'Windows',agent_version:'1.0.0',agent_runtime:'python'},
    {id:'old',os_type:'Windows',agent_version:'2.3.4'},
    {id:'linux',os_type:'Linux',agent_version:'1.0.0',agent_runtime:'python'}],
    releases:[{id:'py',version:'1.0.1'},{id:'ps',version:'1.0.0'}],
    selected:new Set(['new','old','linux']),updatePlatform:'windows'};
  const element={value:'py'};
  const context={state,$:()=>element};
  vm.runInNewContext(helpers+';globalThis.ids=()=>compatibleSelectedIds();globalThis.support=()=>remoteUpdateSupported();',context);
  assert.deepEqual(Array.from(context.ids()),['new']);
  state.updatePlatform='linux';
  assert.deepEqual(Array.from(context.ids()),['linux']);
  assert.equal(context.support(),true);
  element.value='ps';
  assert.deepEqual(Array.from(context.ids()),[]);
  state.updatePlatform='windows';
  assert.deepEqual(Array.from(context.ids()),[]);
});
test('server checks agent family before leasing Python updates',async()=>{
  const source=await readFile(new URL('supabase/functions/device-sync/index.ts',root),'utf8');
  assert.match(source,/body.agentRuntime === "python"/);
  assert.ok(source.indexOf('releasePython !== sourcePython')<source.indexOf('status: "leased"'));
  assert.match(source,/migração inicial para Python exige o instalador completo/);
});
