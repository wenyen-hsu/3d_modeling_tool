import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";
import test from "node:test";
import View from "./static/view-display.js";
import Form from "./static/form.js";

const vector = (values) => ({values:[...values],toArray(){return [...this.values];},fromArray(v){this.values=[...v];}});
const bounds = {min:[0,0,0],max:[10,10,10]};
const html = readFileSync(new URL("./static/index.html",import.meta.url),"utf8");
const renderSource = html.match(/    function renderScene\([^]*?\n    \}/)[0];
test("scene paint applies mounted display preferences before rendering",()=>{
  const calls=[];
  const context={displayUI:{update:()=>calls.push("display")},renderer:{render:()=>calls.push("paint")},scene:{},camera:{},sketchTextViews:[]};
  vm.runInNewContext(`${renderSource}\nrenderScene();`,context);
  assert.deepEqual(calls,["display","paint"]);
});
test("standalone scene paint does not require the optional display controller",()=>{
  let paints=0;
  const context={renderer:{render:()=>paints++},scene:{},camera:{},sketchTextViews:[]};
  vm.runInNewContext(`${renderSource}\nrenderScene();`,context);
  assert.equal(paints,1);
});
test("mounted display update errors remain visible to the caller",()=>{
  const failure=Error("display failed");let paints=0;
  const context={displayUI:{update(){throw failure;}},renderer:{render:()=>paints++},scene:{},camera:{},sketchTextViews:[]};
  assert.throws(()=>vm.runInNewContext(`${renderSource}\nrenderScene();`,context),error=>error===failure);
  assert.equal(paints,0);
});
function fixture(storage={getItem:()=>null,setItem(){}}) {
  const nodes=Object.fromEntries(Object.keys(View.LABELS).map(key=>["view-"+key,{listeners:{},addEventListener(k,fn){this.listeners[k]=fn;}}]));
  const document={getElementById:id=>nodes[id]};
  const window={};vm.runInNewContext(readFileSync(new URL("./static/ui-i18n.js",import.meta.url),"utf8"),{window});
  const camera={position:vector([20,20,20]),up:vector([0,1,0]),aspect:1,fov:45,lookAt(){},updateProjectionMatrix(){}};
  const controls={target:vector([5,5,5]),listeners:{},update(){},addEventListener(k,fn){this.listeners[k]=fn;}};
  const objects={grid:[{}],planes:[{},{},{}],cage:[{},{},{}]};
  const surface={visible:true};let cageVisibility;
  const ui=View.mount({document,ui:window.WorkbenchUI,storage,camera,controls,getObjects:()=>objects,getBounds:()=>bounds,setCageVisible:v=>{cageVisibility=v;}});
  return {nodes,objects,surface,camera,controls,ui,messages:window.WorkbenchUI,cageVisibility:()=>cageVisibility};
}
test("view controls use the existing bilingual namespace",()=>{
  const f=fixture();
  for(const locale of ["en","zh-TW"]){f.messages.setLocale(locale);for(const [key,labels]of Object.entries(View.LABELS))assert.equal(f.messages.t("view."+key),labels[locale==="en"?0:1]);}
});
test("each visibility toggle hides only its THREE object collection and restores it",()=>{
  const f=fixture();
  for(const key of ["grid","planes","cage"]){const node=f.nodes["view-"+key];node.listeners.change({target:{checked:false}});
    assert.ok(f.objects[key].every(o=>o.visible===false));assert.equal(f.surface.visible,true);
    for(const other of ["grid","planes","cage"].filter(k=>k!==key))assert.ok(f.objects[other].every(o=>o.visible));
    assert.equal(f.ui.snapshot()[key],false);node.listeners.change({target:{checked:true}});assert.ok(f.objects[key].every(o=>o.visible));}
  assert.equal(f.cageVisibility(),true);
});
test("visibility and camera persist locally across mounts, including newly rendered objects",()=>{
  const data=new Map(),storage={getItem:k=>data.get(k),setItem:(k,v)=>data.set(k,v)};
  const f=fixture(storage);f.nodes["view-cage"].listeners.change({target:{checked:false}});f.nodes["view-top"].listeners.click();
  const second=fixture(storage);second.ui.sync();assert.equal(second.ui.snapshot().cage,false);assert.deepEqual(second.ui.snapshot().camera,f.ui.snapshot().camera);
  second.objects.cage.push({visible:true});second.ui.sync();assert.ok(second.objects.cage.every(o=>!o.visible));assert.deepEqual([...data.keys()],[View.KEY]);
});
test("front/top/right/iso camera poses have deterministic target, direction, up and enclosing fit",()=>{
  for(const preset of Object.keys(View.DIRECTIONS)){
    const p=View.pose(bounds,preset);assert.deepEqual(p.target,[5,5,5]);assert.deepEqual(p.up,preset==="top"?[0,0,-1]:[0,1,0]);
    const delta=p.position.map(v=>v-5),length=Math.hypot(...delta),direction=View.DIRECTIONS[preset],norm=Math.hypot(...direction);
    delta.forEach((v,i)=>assert.ok(Math.abs(v/length-direction[i]/norm)<1e-12));
    assert.ok(Math.abs(length-Math.sqrt(300)/2/Math.sin(Math.PI/8)*1.1)<1e-10);assert.ok(p.near>0&&p.far>length+Math.sqrt(300)/2);
    assert.ok(Math.hypot(...View.pose(bounds,preset,.5).position.map(v=>v-5))>length);
    const f=fixture();f.nodes["view-"+preset].listeners.click();assert.deepEqual(f.ui.snapshot().camera,{position:p.position,target:p.target,up:p.up});
  }
});
test("fit bounds exclude hidden bodies, include visible bodies and prioritize selected Form",()=>{
  const bodies=[{id:"a",bbox:bounds},{id:"b",mesh:{positions:[100,100,100,200,200,200]}}];
  assert.deepEqual(View.visibleBounds({bodies}),{min:[0,0,0],max:[200,200,200]});
  assert.deepEqual(View.visibleBounds({bodies,configuration_aspects:{active:{hidden:["b"]}}}),bounds);
  assert.deepEqual(View.visibleBounds({bodies,filtered_selection:{kind:"body",id:"a"}}),bounds);
  assert.deepEqual(View.visibleBounds({bodies,filtered_selection:{kind:"body_vertex",xyz:[2,3,4]}}),{min:[2,3,4],max:[2,3,4]});
  assert.deepEqual(View.visibleBounds({mesh_bodies:{m:{id:"m",bbox:bounds}},filtered_selection:{kind:"mesh_body",id:"m"}}),bounds);
  assert.deepEqual(View.visibleBounds({assembly:{parts:[{id:"c",bbox:bounds}]},filtered_selection:{kind:"component",id:"c"}}),bounds);
  assert.deepEqual(View.visibleBounds({bodies:[{id:"a",mesh:{positions:[0,0,0,1,0,0,0,1,0,10,10,10],indices:[0,1,2],tri_face_ids:[3]}}],filtered_selection:{kind:"body_face",owner:"a",local_id:3}}),{min:[0,0,0],max:[1,1,0]});
  assert.deepEqual(View.visibleBounds({bodies,active_form_id:"f",forms:[{id:"f",cage:{vertices:[[2,3,4],[4,5,6]]}}]}),{min:[2,3,4],max:[4,5,6]});
  assert.deepEqual(View.visibleBounds({}),{min:[-1,-1,-1],max:[1,1,1]});
  assert.ok(View.pose({min:[0,0,0],max:[0,0,0]},"front").near>0);
  assert.throws(()=>View.pose({min:[2,0,0],max:[1,0,0]},"front"),/Invalid view bounds/);
});
test("malformed or unavailable browser storage falls back safely without document writes",()=>{
  for(const raw of [null,"{",'[]','{"grid":"false","camera":{"position":[0,0,0]}}'])assert.equal(View.load({getItem:()=>raw}).grid,true);
  const f=fixture({getItem(){throw Error("denied");},setItem(){throw Error("denied");}});
  assert.doesNotThrow(()=>f.nodes["view-fit"].listeners.click());assert.equal(f.ui.snapshot().grid,true);
});

test("sketch Fit frames rendered geometry without changing Look at selection precedence", () => {
  const sketch = {min:[-20,-12,0],max:[60,24,0]};
  const solid = {id:"body", bbox:{min:[0,0,1],max:[10,10,10]}};
  const empty = {bodies:[]};
  assert.deepEqual(View.visibleBounds(empty, sketch), sketch);
  assert.deepEqual(View.pose(View.visibleBounds(empty, sketch), "front").target, [20,6,0]);
  assert.deepEqual(View.visibleBounds({bodies:[solid]}, sketch), {min:sketch.min,max:[60,24,10]});
  assert.deepEqual(View.visibleBounds({bodies:[solid],filtered_selection:{kind:"body",id:solid.id}}, sketch), solid.bbox);
  assert.deepEqual(View.visibleBounds({filtered_selection:{points3:[[35,5,0],[40,5,0]]}}, sketch),
    {min:[35,5,0],max:[40,5,0]});
  assert.deepEqual(View.visibleBounds(empty, null), {min:[-1,-1,-1],max:[1,1,1]});
});

test("creased surface normals split into fans without changing triangle coordinates or input mesh",()=>{
  const cage={vertices:[[0,0,0],[0,1,0],[1,1,0],[1,0,0],[0,0,1],[0,1,1]],faces:[[0,1,2,3],[1,0,4,5]],creases:[[0,1]]};
  const mesh={positions:cage.vertices.flat(),indices:[0,1,2,0,2,3,1,0,4,1,4,5]},copy=JSON.stringify(mesh);
  const rendered=Form.renderMesh({cage,mesh});assert.equal(rendered.positions.length/3,8);
  const triangles=m=>m.indices.map(i=>m.positions.slice(i*3,i*3+3));assert.deepEqual(triangles(rendered),triangles(mesh));assert.equal(JSON.stringify(mesh),copy);
  const n=i=>rendered.normals.slice(rendered.indices[i]*3,rendered.indices[i]*3+3);
  assert.ok(Math.abs(n(0).reduce((sum,x,i)=>sum+x*n(6)[i],0))<1e-12);
  assert.strictEqual(Form.renderMesh({cage:{...cage,creases:[]},mesh}),mesh);
  assert.strictEqual(Form.renderMesh({cage:{...cage,creases:[]},mesh:{positions:[],indices:[]}}).positions.length,0);
  assert.ok(View.pose(bounds,null,1,45,[0,0,0]).position.every(Number.isFinite));
});
