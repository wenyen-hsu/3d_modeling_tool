(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.ViewDisplay = api;
})(typeof globalThis === "undefined" ? this : globalThis, function () {
  "use strict";
  const KEY = "cadworkbench.view";
  const LABELS = {
    settings: ["Display settings", "顯示設定"], grid: ["Grid", "格線"],
    planes: ["Origin / construction planes", "原點／建構平面"], cage: ["Form cage overlay", "造型控制籠疊圖"],
    front: ["Front", "前視"], top: ["Top", "上視"], right: ["Right", "右視"],
    iso: ["Iso", "等角視"], fit: ["Fit / Look at", "符合視窗／正視選取"],
  };
  const DIRECTIONS = {front:[0,0,1], top:[0,1,0], right:[1,0,0], iso:[1,.7,1.15]};
  const finite3 = (v) => Array.isArray(v) && v.length === 3 && v.every(Number.isFinite);
  function visibleBounds(model, sketchBounds) {
    const points = [];
    const hidden = new Set(model?.configuration_aspects?.active?.hidden || []);
    const selection=model?.filtered_selection;
    const selectedBody=(model?.bodies || []).find(b=>b.id===(selection?.owner||selection?.id));
    if(finite3(selection?.xyz))points.push(selection.xyz);
    else if(selectedBody&&!hidden.has(selectedBody.id)){
      const mesh=selectedBody.mesh;
      if(selection.kind==="body_edge"&&mesh?.edges?.[selection.local_id]){
        const edge=mesh.edges[selection.local_id];for(let i=0;i<edge.length;i+=3)points.push(edge.slice(i,i+3));
      }else if(selection.kind==="body_face"&&mesh?.tri_face_ids){
        mesh.tri_face_ids.forEach((id,i)=>{if(id===selection.local_id)for(const v of mesh.indices.slice(3*i,3*i+3))points.push(mesh.positions.slice(3*v,3*v+3));});
      }else if(selectedBody.bbox||mesh?.bbox){const b=selectedBody.bbox||mesh.bbox;points.push(b.min,b.max);}
    }else if(selection?.kind==="mesh_body"){
      const b=model.mesh_bodies?.[selection.id];if(b&&!hidden.has(b.id))points.push(...(b.bbox?[b.bbox.min,b.bbox.max]:b.vertices));
    }else if(selection?.kind==="component"){
      const b=model.assembly?.parts?.find(p=>p.id===selection.id)?.bbox;if(b)points.push(b.min,b.max);
    }else if(selection?.points3)points.push(...selection.points3);
    const active = model?.forms?.find(f=>f.id===model.active_form_id);
    if (!points.length&&active) points.push(...active.cage.vertices);
    else if(!points.length) {
      for (const body of model?.bodies || []) {
        if (hidden.has(body.id)) continue;
        const bbox = body.bbox || body.mesh?.bbox;
        if(bbox)points.push(bbox.min,bbox.max);
        else {const ps=body.mesh?.positions || [];for(let i=0;i<ps.length;i+=3)points.push(ps.slice(i,i+3));}
      }
      for(const body of Object.values(model?.mesh_bodies || {}))if(!hidden.has(body.id))points.push(...(body.bbox?[body.bbox.min,body.bbox.max]:body.vertices));
      for(const body of model?.assembly?.parts || [])if(!hidden.has(body.id)&&body.bbox)points.push(body.bbox.min,body.bbox.max);
      for(const form of model?.forms || [])points.push(...form.cage.vertices);
      if (sketchBounds) points.push(sketchBounds.min, sketchBounds.max);
    }
    if(!points.length)return {min:[-1,-1,-1],max:[1,1,1]};
    return points.reduce((b,p)=>({min:b.min.map((v,i)=>Math.min(v,p[i])),max:b.max.map((v,i)=>Math.max(v,p[i]))}),{min:[...points[0]],max:[...points[0]]});
  }
  function load(storage) {
    const state = {grid:true, planes:true, cage:true, preset:null, fitted:false};
    try {
      const saved = JSON.parse(storage?.getItem(KEY));
      for (const key of ["grid", "planes", "cage", "fitted"]) if (typeof saved?.[key] === "boolean") state[key] = saved[key];
      if (Object.hasOwn(DIRECTIONS, saved?.preset)) state.preset = saved.preset;
      const p = saved?.camera;
      if (p && [p.position,p.target,p.up].every(finite3) && Math.hypot(...p.up)>0 &&
          Math.hypot(...p.position.map((v,i)=>v-p.target[i]))>0) state.camera = p;
    } catch (_) { /* Browser storage may be disabled or contain an older preference. */ }
    return state;
  }
  function pose(bounds, preset, aspect=1, fov=45, direction=DIRECTIONS.iso) {
    if (!bounds || !finite3(bounds.min) || !finite3(bounds.max) || bounds.min.some((v,i)=>v>bounds.max[i])) throw new TypeError("Invalid view bounds");
    const target = bounds.min.map((v,i)=>(v+bounds.max[i])/2);
    const radius = Math.max(Math.hypot(...bounds.max.map((v,i)=>v-bounds.min[i]))/2, .5);
    const half = Math.atan(Math.tan(fov*Math.PI/360)*Math.min(1,Math.max(.01,aspect)));
    const distance = radius/Math.sin(half)*1.1;
    const vector = DIRECTIONS[preset] || (Math.hypot(...direction)>1e-12?direction:DIRECTIONS.iso);
    const length = Math.hypot(...vector);
    return {position:target.map((v,i)=>v+vector[i]/length*distance),target,
      up:preset==="top"?[0,0,-1]:[0,1,0],near:radius/100,far:distance+radius*20};
  }
  function mount({document, ui, storage, camera, controls, getObjects, getBounds, setCageVisible=()=>{}}) {
    const messages = {en:{}, "zh-TW":{}};
    for (const [key, labels] of Object.entries(LABELS)) {
      messages.en[key]=labels[0]; messages["zh-TW"][key]=labels[1];
    }
    ui.registerMessages("view",messages);
    const state = load(storage);
    let first = true;
    const cameraState = () => ({position:camera.position.toArray(),target:controls.target.toArray(),up:camera.up.toArray()});
    function persist() {
      try { storage?.setItem(KEY, JSON.stringify({...state,camera:cameraState()})); } catch (_) { /* Storage is optional. */ }
    }
    function visibility() {
      setCageVisible(state.cage);
      const objects = getObjects();
      for (const key of ["grid","planes","cage"]) for (const object of objects[key]) object.visible=state[key];
      for (const key of ["grid","planes","cage"]) document.getElementById("view-"+key).checked=state[key];
    }
    function apply(p) {
      controls.enableDamping=false; controls.update();
      camera.position.fromArray(p.position); camera.up.fromArray(p.up); controls.target.fromArray(p.target);
      if (p.near) {camera.near=p.near;camera.far=p.far;}
      camera.lookAt(controls.target);camera.updateProjectionMatrix();controls.enableDamping=true;
    }
    function fit(preset=state.preset) {
      const direction=camera.position.toArray().map((v,i)=>v-controls.target.toArray()[i]);
      apply(pose(getBounds(),preset,camera.aspect,camera.fov,direction));
    }
    for (const key of ["grid","planes","cage"]) document.getElementById("view-"+key).addEventListener("change", (event) => {
      state[key]=event.target.checked;visibility();persist();
    });
    for (const key of ["front","top","right","iso","fit"]) document.getElementById("view-"+key).addEventListener("click", () => {
      state.fitted=true;if(key!=="fit")state.preset=key;fit();persist();
    });
    controls.addEventListener("start",()=>{state.preset=null;});
    controls.addEventListener("end",()=>{persist();});
    ui.applyTranslations();visibility();
    return {
      sync() {visibility();if(first&&state.camera)apply(state.camera);else if(state.fitted)fit();first=false;},
      refresh:visibility,
      update() {if(!state.preset)controls.update();},
      snapshot() {return {...state,camera:cameraState(),objects:Object.fromEntries(Object.entries(getObjects()).map(([key,objects])=>[key,objects.map(o=>o.visible)]))};},
    };
  }
  return {KEY,LABELS,DIRECTIONS,load,pose,visibleBounds,mount};
});
