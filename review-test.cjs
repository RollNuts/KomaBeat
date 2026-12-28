// Exercise the actual, network-free controller with a minimal DOM and audio clock.
// This tests logic only. It doesn't assert browser codecs or physical A/V sync.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const html = fs.readFileSync(path.join(__dirname, 'render/review.html'), 'utf8');
const script = html.split('<script>').at(-1).split('</script>')[0];

function fixture(portable = false) {
  const files = [], starts = [], stops = [], curves = [], handlers = {};
  class Element {
    constructor(tag) {
      Object.assign(this, { tagName: tag.toUpperCase(), children: [], dataset: {}, style: {},
        attributes: {}, classList: { add(){}, remove(){} }, clientWidth: 188, clientHeight: 78,
        paused: true, playbackRate: 1, currentTime: 0, hidden: true, textContent: '' });
    }
    append(...nodes) { this.children.push(...nodes); }
    replaceChildren(...nodes) { this.children = nodes; }
    getContext() { return new Proxy({}, { get: (o, k) => o[k] ?? (() => {}) }); }
    setAttribute(k, v) { this.attributes[k] = v; }
    pause() { this.paused = true; this.onpause?.(); }
    play() { this.paused = false; this.onplay?.(); this.onplaying?.(); return Promise.resolve(); }
    click() { if (this.download) files.push(this.download); return this.onclick?.(); }
  }
  class Audio {
    constructor() { this.currentTime = 10; this.destination = {}; }
    async resume() {}
    async decodeAudioData() { return {duration: 3}; }
    createChannelSplitter() { return { connect(){} }; }
    createChannelMerger() { return { connect(){} }; }
    createGain() { return { connect(){}, gain: { setValueCurveAtTime(...a){curves.push(a);} } }; }
    createBufferSource() { return { connect(){}, disconnect(){}, playbackRate: {},
      start(...a) { starts.push(a); }, stop() { stops.push(true); } }; }
  }
  const nodes = {}, tabs = [];
  for (const [,tag,attr] of html.matchAll(/<(\w+)([^>]+)>/g)) {
    const id = attr.match(/\bid="([^"]+)"/)?.[1];
    const tab = attr.match(/\bdata-tab="([^"]+)"/)?.[1];
    const el = new Element(tag);
    if (id) nodes[id] = el;
    if (tab) { el.dataset.tab = tab; tabs.push(el); }
  }
  const clips = [{id:'one',file:'one.mp4',frames:24},{id:'two',file:'two.mp4',frames:24}];
  nodes.kbdata.textContent = JSON.stringify({
    plan:{format:'komabeat/1',name:'<b>Scene</b>',fps:24,bpm:120,clips,
      markers:[12,36],cues:[{at:12,note:'contact'}],audio:[
        {file:'score.wav',role:'music',duck:[[12,4,-6]]},
        {file:'cue.wav',role:'effect',at:24,lead_ms:25,pan:-.25,frames:12,fade_out:2}
      ],plates:[{file:'lamp.mp4',mode:'screen',at:8,frames:20,opacity:.3}]},
    report:{tech_version:1,fps:24,frames:48,size:[720,1280],warning:[],file:'draft.mp4',
      technical_status:'pass',stage:'draft',cuts:clips.map((c,i)=>({...c,start:i*24}))},
    beats:[0,12,24,36],wave:[10,5,20],proxies:[['score.wav','YQ=='],['cue.wav','Yg==']],
    movie:portable?'Yw==':''
  });
  const document = {
    getElementById(id) { assert.ok(nodes[id], 'missing #' + id); return nodes[id]; },
    createElement: t=>new Element(t),
    querySelectorAll(selector){ return selector==='[data-tab]'? tabs : []; }
  };
  let blob;
  const scope = vm.createContext({console, document, Blob, atob, URL:{
    createObjectURL(b){blob=b;return 'blob:local';}, revokeObjectURL(){}},
    window:{AudioContext:Audio, addEventListener(k,cb){handlers[k]=cb;}},
    requestAnimationFrame(){},setTimeout:fn=>fn(),devicePixelRatio:2});
  const run = code=>vm.runInContext(code,scope,{timeout:1200});
  run(script);
  const tab = name => tabs.find(b=>b.dataset.tab===name).click();
  function set(label,n) {
    const el=nodes.controls.children.find(e=>e.children[0]?.textContent===label)?.children[1];
    assert.ok(el, 'missing field '+label);
    el.valueAsNumber=n; el.onchange();
  }
  function tap(label) {
    function locate(el) {
      if(el.textContent===label) return el;
      for(const child of el.children){const found=locate(child);if(found)return found;}
    }
    assert.ok(locate(nodes.controls),'missing button '+label);locate(nodes.controls).click();
  }
  return {run,nodes,tab,set,tap,starts,stops,curves,files,handlers,exported:async()=>JSON.parse(await blob.text())};
}

test('review seeks by frame, respects bounds and loads both media modes',()=>{
  const {run,nodes,handlers}=fixture();
  assert.equal(nodes.name.textContent,'<b>Scene</b>');
  assert.equal(nodes.vid.src,'draft.mp4');
  assert.equal(nodes.cueList.children.length,4);
  nodes.cueList.children[1].click();assert.equal(run('frame'),12);
  nodes.next.click();assert.equal(run('frame'),13);
  handlers.keydown({key:'ArrowRight',shiftKey:true,target:nodes.vid,preventDefault(){}});
  assert.equal(run('frame'),25);
  run('seek(1000)');assert.equal(run('frame'),47);
  run('seek(-14)');assert.equal(run('frame'),0);
  assert.equal(fixture(true).nodes.vid.src,'data:video/mp4;base64,Yw==');
});

test('review edits camera and grade, previews, undoes and exports only the plan',async()=>{
  const {run,nodes,tab,set,tap,exported,files}=fixture(true);
  run('seek(31)');tab('camera');tap('表示中のカットを選択');tap('表示コマに追加');
  tap('表示コマに追加');assert.equal(run('plan.clips[1].camera.length'),1);
  set('倍率',1.25);set('倍率',9);
  nodes.optics.click();assert.match(nodes.vid.style.transform,/scale\(1.25\)/);
  nodes.undo.click();assert.equal(run('plan.clips[1].camera[0][1]'),1);
  nodes.redo.click();assert.equal(run('plan.clips[1].camera[0][1]'),1.25);
  tab('grade');set('彩度',1.15);
  assert.match(nodes.vid.style.filter,/saturate\(1.15\)/);
  nodes.optics.click();assert.equal(nodes.vid.style.transform,'');
  tab('plates');set('強さ　0〜1',.22);
  tab('audio');set('音量 (dB)',-6);
  nodes.save.click();assert.deepEqual(files,['edit-next.json']);
  const data=await exported();
  assert.equal(data.audio[0].gain_db,-6);
  assert.equal(data.plates[0].opacity,.22);
  assert.equal(data.clips[1].camera[0][0],7);
  assert.equal(data.grade.saturation,1.15);
  for(const k of ['movie','proxies','report'])assert.equal(data[k],undefined);
  assert.equal(run('dirty'),false);
  nodes.undo.click();assert.equal(run('dirty'),true);
  tab('camera');tap('このキーフレームを削除');assert.equal(run('plan.clips[1].camera'),undefined);
});

test('audition schedules transients and ducks, re-cues after seeks and restores original audio',async()=>{
  const {nodes,run,starts,stops,curves}=fixture();
  await nodes.listenBtn.click();assert.equal(nodes.vid.muted,true);
  assert.equal(starts.length,0);nodes.play.click();
  assert.equal(starts.length,2);
  assert.ok(Math.abs(starts[1][0]-starts[0][0]-.975)<.000001);
  assert.ok(Math.min(...curves[0][0])<.53);
  assert.equal(curves[1][0].at(-1),0);
  run('seek(37)');assert.equal(stops.length,2);
  nodes.play.click();assert.equal(starts.length,3);
  assert.ok(starts[2][1]>1.54);
  await nodes.listenBtn.click();
  assert.equal(nodes.vid.muted,false);assert.equal(stops.length,3);
});
