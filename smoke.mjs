// Exercise the built frontend with mock Decky hooks, without a running Steam client.
import {strict as assert} from 'node:assert';
import {readFile} from 'node:fs/promises';
import ts from 'typescript';
const librarySource=await readFile('src/library.ts','utf8');
const js=ts.transpileModule(librarySource,{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2020}}).outputText;
const {listeningPeriod,sections}=await import('data:text/javascript;base64,'+Buffer.from(js).toString('base64'));
const now=new Date(2026,11,25,12);
const dates=[[25,11,"Today"],[21,11,"This week"],[20,11,"This month"],[25,8,"Last 3 months"],
  [24,8,"Last 6 months"],[25,5,"Last 6 months"],[24,5,"This year"]];
for(const [day,month,label] of dates)assert.equal(listeningPeriod(+new Date(2026,month,day)/1000,now),label);
assert.equal(listeningPeriod(+new Date(2025,11,31)/1000,now),"Older");
assert.equal(listeningPeriod(+new Date(2025,11,31)/1000,new Date(2026,0,1)),"This week");
assert.equal(listeningPeriod(+new Date(2026,1,28)/1000,new Date(2026,4,31)),"Last 3 months");
assert.equal(listeningPeriod(0,now),"No listening history");
assert.deepEqual(sections([{title:"Étoile"},{title:"East"},{title:"Gideon"}],"title").map(g=>[g.title,g.count]),[["E",2],["G",1]]);
assert.deepEqual(sections([{series:"The Locked Tomb"},{series:"Mistborn"},{}],"series").map(g=>g.title),["L","M","No series"]);
const jsx=(type,props)=>({type,props});
const init='__DECKY_SECRET_INTERNALS_DO_NOT_USE_OR_YOU_WILL_BE_FIRED_deckyLoaderAPIInit';
const calls=[];
let fixture,coverState,playGate,shelveGate;
let samples=0,audible=false;
let state=null, updateReply, needsAudibleShortcut=false, progressBytes=null, bookGate=null;
globalThis.window={[init]:{connect:()=>({_version:3,callable:(name)=>async (...args)=>{calls.push([name,...args]);if(name==="remove_samples"){samples=0;return "Removed 2 sample books.";}
if(name==="shelve_for_switch")return shelveGate;
if(name==="play_local"&&playGate)return playGate;
if(name==="library_page"){
  const items=fixture??[
    {id:"opaque",title:"Example",author:"Reader",resume:63,duration:96,offline:true},
    {id:"cache",title:"Cached",author:"",resume:0,duration:96,offline:false}];
  const offset=args[3];
  return {covers:coverState,samples,audible,needsAudibleShortcut,items:items.slice(offset,offset+40),total:items.length,
    nextOffset:offset+40<items.length?offset+40:null};
}
if(name==="control"&&args[0]==="audible"){needsAudibleShortcut=false;return "Open Bookside Audible US.";}
if(name==="check_update"||name==="prepare_update")return updateReply;if(name==="download_progress")return progressBytes;if(name==="download_book")return bookGate?bookGate:"";return "";}})}};
globalThis.DFL={Button:'transport',Focusable:'focus',PanelSection:'group',PanelSectionRow:'row',ButtonItem:'button',ProgressBar:'bar'};
globalThis.SP_JSX={jsx,jsxs:jsx,Fragment:'fragment'};
globalThis.SP_REACT={useState:v=>[typeof v==='object'&&v.status&&state?state:v,()=>{}],useEffect:()=>{},useRef:v=>({current:v})};
const bundle=await readFile('dist/index.js','utf8');
const {default:plugin}=await import("data:text/javascript;base64,"+Buffer.from(bundle).toString("base64"));
const book=plugin();
assert.equal(book.name,"Bookside");
function buttons(node,result=[]){
  if(Array.isArray(node))node.forEach(n=>buttons(n,result));
  if(node?.type==='button')result.push(node.props);
  if(node?.type==='transport'&&node.props.className?.startsWith("bookside-action "))
    result.push({...node.props,children:node.props['aria-label']});
  if(node?.props)buttons(node.props.children,result);
  return result;
}
function assertPlayerStack(offline){
  const stack=find(book.content.type(),n=>n.props?.className==="bookside-player-stack");
  const children=stack.props.children.filter(Boolean);
  assert.equal(children[0].props.className,"bookside-player");
  assert.equal(children.at(-1).props.className,"bookside-actions");
  assert.deepEqual(buttons(children.at(-1)).map(b=>b.children),
    offline?["My Library","Stop offline playback"]:["My Library"]);
}
state={status:"Closed",active:false,art:""};
assertPlayerStack(false);
state=null;
function checkTools(){
  const stack=find(book.content.type(),n=>n.props?.className==="bookside-tools-stack");
  assert.ok(stack);
  assert.ok(!find(stack,n=>n.type==="row"),"Steam row margins must not affect utility spacing");
  return buttons(stack).map(b=>b.children);
}
assert.deepEqual(checkTools(),["Check for updates","Performance & settings"]);
const first=buttons(book.content.type());
await first.find(b=>b.children==="Performance & settings").onClick();
assert.deepEqual(calls,[["control","check"]]);
state={offline:true,active:true,status:"Playing",cpu:0.2,ram:128,length:50,position:20,book:"Test"};
for(const label of ["Create Native Setup shortcut","Steam artwork","Steam shortcut","Install and apply template","Unabridged","Legion Go S · Controls"]){
  assert.ok(!JSON.stringify(book.content.type()).includes(label));
  assert.ok(!bundle.includes(label));
}

// Exercise the generated slider and source selector with the same Decky callbacks
// used by a controller or touch gesture. No live Steam or audio server required.
globalThis.window.setTimeout=setTimeout;
globalThis.DFL.SliderField="slider";
globalThis.DFL.Dropdown="dropdown";
globalThis.DFL.Router={MainRunningApp:{appid:93,display_name:"Rally"}};
const game={volume:100,key:"22:33:44",app:"93",name:"Rally",binary:"rally.exe",game:false};
const other={volume:70,key:"32:33:66",app:"",name:"Music",binary:"music",game:false};
function find(tree,match){
  if(!tree)return;
  if(Array.isArray(tree))return tree.map(x=>find(x,match)).find(Boolean);
  if(match(tree))return tree;
  return find(tree.props?.children,match);
}
function mixer(mix){
  state.mix=mix;
  const component=find(book.content.type(),node=>node.props?.mix);
  return component.type(component.props);
}
const mix={bookVolume:100,position:50,selected:"",options:[other,game],error:""};
const playbackRow=()=>find(book.content.type(),n=>n.type==="focus"&&n.props["flow-children"]==="horizontal").props.children;
state.mix=mix;
assertPlayerStack(true);
const nativePanel=find(book.content.type(),node=>node.props?.title==="Native player");
assert.deepEqual(buttons(nativePanel).map(b=>b.children),["My Library","Stop offline playback"]);
assert.deepEqual(buttons(mixer(mix)).map(b=>b.children),["Reset balance"]);
const row=playbackRow();
assert.deepEqual(row.map(b=>b.props["aria-label"]),["Rewind 30 seconds","Pause","Forward 30 seconds"]);
calls.length=0;
for(const i of [0,2]){
  const skip=row[i].props.children;
  const icon=skip.type(skip.props);
  assert.equal(find(icon,n=>n.type==="text").props.children,"30");
  assert.equal(!!find(icon,n=>n.type==="path").props.transform,i===2);
}
for(const b of row){
  assert.equal(b.props.style.background,"transparent");
  assert.ok(!Array.isArray(b.props.children));
  assert.equal(b.props.disabled,false);
  await b.props.onClick();
}
state.status="Paused";
assert.equal(playbackRow()[1].props["aria-label"],"Play");
await playbackRow()[1].props.onClick();
assert.deepEqual(calls,[["control","back"],["control","toggle"],["control","forward"],["control","toggle"]]);
state.active=false;
assert.ok(playbackRow().every(b=>b.props.disabled));
state.active=true;
state.status="Playing";
console.log("Inline playback row, both 30-second skips, pause, resume and inactive state passed.");
const panel=mixer(mix);
const slider=find(panel,node=>node.type==="slider").props;
assert.equal(slider.disabled,false);
assert.deepEqual([slider.min,slider.value,slider.max,slider.resetValue],[0,50,100,50]);
calls.length=0;
for(const value of [0,15,45,80,100])slider.onChange(value);
await new Promise(resolve=>setTimeout(resolve,220));
assert.deepEqual(calls,[["balance",game.key,0],["balance",game.key,100]]);
const noGame=mixer({...mix,options:[other]});
assert.equal(find(noGame,node=>node.type==="slider").props.disabled,true);
find(noGame,node=>node.type==="dropdown").props.onChange({data:other.key});
assert.deepEqual(calls.at(-1),["balance",other.key,50]);
const adjusted=mixer({...mix,selected:game.key,position:25});
const label=find(adjusted,node=>node.type==="slider").props.label;
assert.ok(JSON.stringify(label).includes("75%")&&JSON.stringify(label).includes("25%"));
await buttons(adjusted).find(b=>b.children==="Reset balance").onClick();
assert.deepEqual(calls.at(-1),["reset_mix",game.key]);
console.log("Mixer controls, rapid drag, automatic and manual source selection, and center reset passed.");

function sliders(tree,items=[]){
  if(Array.isArray(tree))tree.forEach(t=>sliders(t,items));
  if(tree?.type==="slider")items.push(tree.props);
  if(tree?.props)sliders(tree.props.children,items);
  return items;
}
const realistic=mixer({...mix,bookVolume:60,position:75,options:[{...game,volume:80}]});
const controls=sliders(realistic);
assert.deepEqual(controls.map(c=>c.value),[75,60,80]);
const readout=JSON.stringify(controls[0].label);
for(const text of ["📖","🎮","Balance","25%","75%"])assert.ok(readout.includes(text));
assert.ok(JSON.stringify(controls[1].label).includes("📖"));
assert.ok(JSON.stringify(controls[2].label).includes("🎮"));
for(const [bookVolume,volume] of [[100,100],[60,80],[0,45]]){
  for(let position=0;position<=100;position++){
    const [balance,book,gameSlider]=sliders(mixer({...mix,bookVolume,position,options:[{...game,volume}]}));
    const shares=JSON.stringify(balance.label.props.children).match(/\d+%/g);
    assert.deepEqual(shares,[(100-position)+"%",position+"%"]);
    assert.deepEqual([book.value,gameSlider.value],[bookVolume,volume]);
  }
}
console.log("All 101 balance positions total 100% across three independent volume settings.");
const alone=sliders(mixer({...mix,options:[]}));
assert.deepEqual(alone.map(x=>x.disabled),[true,false,true]);
const memory=new Map();
window.localStorage={getItem:k=>memory.get(k),setItem:(k,v)=>memory.set(k,v)};
calls.length=0;
controls[1].onChange(15);
controls[1].onChange(20);
controls[1].onChange(30);
controls[2].onChange(75);
controls[0].onChange(50);
await new Promise(resolve=>setTimeout(resolve,450));
assert.deepEqual(calls,[["volume","book",game.key,15],["volume","book",game.key,30],["volume","game",game.key,75],["balance",game.key,50]]);
assert.equal(memory.get("bookside.game.level.93"),"75");
assert.ok(buttons(mixer(mix)).find(b=>b.children.includes("Recall game volume · ")));
console.log("Three-slider labels, balance shares, independent input, per-game memory and solo mode passed.");

const centered=buttons(mixer({...mix,position:50,bookVolume:60,options:[{...game,volume:80}]})).find(b=>b.children==="Reset balance");
assert.equal(centered.disabled,false);
await centered.onClick();
assert.deepEqual(calls.at(-1),["reset_mix",game.key]);
assert.equal(memory.get("bookside.game.level.93"),"100");
assert.equal(buttons(mixer(mix)).find(b=>b.children==="Reset balance").disabled,true);
for(const change of [{position:51},{bookVolume:99},{options:[{...game,volume:99}]}]){
  assert.equal(buttons(mixer({...mix,...change})).find(b=>b.children==="Reset balance").disabled,false);
}
const soloPanel=mixer({...mix,options:[],position:25});
assert.match(JSON.stringify(soloPanel),/No game audio detected/);
assert.deepEqual(sliders(soloPanel).map(s=>s.disabled),[true,false,true]);
assert.equal(buttons(soloPanel).find(b=>b.children==="Reset balance").disabled,true);
assert.ok(!find(soloPanel,n=>n.type==="dropdown"));
const longName="A very long game name that extends beyond the width of the panel";
const picker=find(mixer({...mix,options:[{...game,name:longName}],selected:game.key}),n=>n.type==="dropdown").props;
assert.equal(picker.rgOptions[0].label,longName);
assert.equal(picker.renderButtonValue(longName).props.className,"bookside-source-name");
console.log("Full reset at center and game volume memory passed.");

const press=label=>buttons(book.content.type()).find(b=>b.children===label).onClick();
let compactMemory;
const normal=SP_REACT.useState;
state={...state,offline:false,active:false,ram:null};
{ let browsing=false;
SP_REACT.useState=v=>v===false?[browsing,t=>browsing=t]:normal(v);
await press("My Library");
assert.ok(browsing);
const view=book.content.type();
const hooks=[],effects=[];
let slot=0;
SP_REACT.useState=v=>{
  const n=slot++;
  if(!(n in hooks))hooks[n]=typeof v==="function"?v():v;
  return [hooks[n],value=>hooks[n]=typeof value==="function"?value(hooks[n]):value];
};
const oldEffect=SP_REACT.useEffect,oldRef=SP_REACT.useRef;
SP_REACT.useEffect=f=>effects.push(f);
const ref={current:-1};
SP_REACT.useRef=()=>ref;
const render=()=>{slot=0;effects.length=0;return view.type(view.props);};
const oldTimer=window.setTimeout;
let timer;
window.setTimeout=f=>{timer=f;};
const firstRequest=()=>calls.filter(c=>c[0]==="library_page"&&c[4]===0).at(-1);
const loadPage=async()=>{render();effects[0]();await timer();return render();};
let panel=await loadPage();
assert.equal(panel.props.title,"My Library");
assert.deepEqual(firstRequest(),["library_page","","continue",false,0,true]);
const setupButton=()=>buttons(panel).find(b=>b.children==="Create Audible US shortcut");
assert.ok(!setupButton());
needsAudibleShortcut=true;
panel=await loadPage();
await setupButton().onClick();
assert.deepEqual(calls.at(-1),["control","audible"]);
panel=await loadPage();
assert.ok(!setupButton());
assert.ok(JSON.stringify(panel).includes("Open Bookside Audible US."));
assert.ok(!find(panel,n=>n.props?.children==="Next"));
fixture=Array.from({length:140},(_,i)=>({id:"volume"+i,title:"Book "+i,author:"Evan Jerry",surname:"jerry",
  offline:true,resume:0,duration:96,series:i<70?"The Tower":"Winter",number:String(i+1),recent:i===0?100:0}));
panel=await loadPage();
assert.deepEqual(calls.at(-1),["library_page","","continue",false,120,false]);
assert.ok(find(panel,n=>n.props?.book?.id==="volume139"));
assert.ok(JSON.stringify(panel).includes("No listening history"));
find(panel,n=>n.props?.placeholder).props.onChange({target:{value:"Reader"}});
const sortButton=label=>find(panel,n=>n.props?.children===label&&n.props?.["aria-pressed"]!==undefined);
assert.equal(sortButton("Recent").props["aria-pressed"],true);
for(const [label,value] of [["Title","title"],["Series","series"],["Author","author"],["Recent","continue"],["Author","author"]]){
  sortButton(label).props.onClick();
  panel=await loadPage();
  assert.deepEqual(firstRequest(),["library_page","Reader",value,false,0,false]);
  assert.equal(sortButton(label).props["aria-pressed"],true);
  const headings=()=>{const rows=[];find(panel,n=>{if(n.props?.className==="bookside-group")rows.push(n);return false;});return rows;};
  if(value==="series"){
    assert.equal(headings().length,2);
    assert.ok(find(panel,n=>n.props?.book?.id==="volume69"));
    assert.ok(!find(panel,n=>n.props?.book?.id==="volume70"));
    headings()[1].props.onClick();panel=render();
    assert.ok(find(panel,n=>n.props?.book?.id==="volume139"));
    assert.ok(!find(panel,n=>n.props?.book?.id==="volume69"));
  }
  if(value==="author"){
    assert.equal(headings().length,1);
    headings()[0].props.onClick();panel=render();
    assert.ok(!find(panel,n=>n.props?.book));
    headings()[0].props.onClick();panel=render();
    assert.ok(find(panel,n=>n.props?.book?.id==="volume139"));
  }
  assert.equal(["Title","Author","Recent","Series"].filter(k=>sortButton(k).props["aria-pressed"]).length,1);
}
fixture=undefined;
const previousHooks=hooks.splice(0);
panel=render();
assert.equal(sortButton("Author").props["aria-pressed"],true);
hooks.splice(0,hooks.length,...previousHooks);
panel=render();
console.log("All four sort buttons reset scrolling, preserve search and remember the selection.");
find(panel,n=>n.props?.label==="Downloaded only").props.onChange(true);
panel=await loadPage();
assert.deepEqual(firstRequest(),["library_page","Reader","author",true,0,false]);
for(const [label,value] of [["Recent","continue"],["Title","title"],["Author","author"]]){
  sortButton(label).props.onClick();
  panel=await loadPage();
  assert.deepEqual(firstRequest(),["library_page","Reader",value,true,0,false]);
}
const libraryButton=label=>find(panel,n=>n.props?.["aria-label"]===label)?.props;
assert.ok(libraryButton("Back to player"));
libraryButton("Refresh").onClick();
panel=await loadPage();
assert.deepEqual(firstRequest(),["library_page","Reader","author",true,0,true]);
assert.ok(!JSON.stringify(panel).includes("Import from Audible"));
assert.ok(!buttons(panel).some(b=>b.children==="Remove sample books"));
assert.ok(!buttons(panel).some(b=>b.children==="Refresh Audible"));
audible=true;
panel=await loadPage();
coverState={running:true,done:87,total:150,bytes:0,failed:0};
panel=await loadPage();
assert.equal(find(panel,n=>n.type==="bar").props.nProgress,58);
coverState={running:false,done:150,total:150,bytes:10485760,failed:1};
panel=await loadPage();
assert.ok(JSON.stringify(panel).includes("10.0"));
assert.ok(JSON.stringify(panel).includes("1 unavailable"));
coverState=undefined;
assert.ok(!calls.some(c=>c[0]==="refresh_audible"));
assert.ok(!libraryButton("Refresh Audible"));
libraryButton("Refresh").onClick();panel=render();
assert.equal(libraryButton("Refresh")["aria-expanded"],true);
assert.ok(libraryButton("Scan device")&&libraryButton("Refresh Audible"));
const cancel=()=>find(panel,n=>n.props?.className==="bookside-library").props.onCancel({stopPropagation(){}});
cancel();panel=render();
assert.ok(browsing&&!libraryButton("Scan device"));
libraryButton("Refresh").onClick();panel=render();
libraryButton("Scan device").onClick();panel=await loadPage();
assert.equal(firstRequest().at(-1),true);
assert.ok(!calls.some(c=>c[0]==="refresh_audible"));
libraryButton("Refresh").onClick();panel=render();
await libraryButton("Refresh Audible").onClick();
assert.deepEqual(calls.at(-1),["refresh_audible"]);
panel=await loadPage();
assert.equal(firstRequest().at(-1),true);
assert.ok(!libraryButton("Refresh Audible"));
cancel();assert.equal(browsing,false);browsing=true;
libraryButton("Back to player").onClick();assert.equal(browsing,false);browsing=true;
console.log("Library back navigation, cancel and explicit offline and Audible refresh paths passed.");
audible=false;
samples=2;
panel=await loadPage();
await buttons(panel).find(b=>b.children==="Remove sample books").onClick();
assert.deepEqual(calls.at(-1),["remove_samples"]);
panel=render();
assert.ok(!buttons(panel).some(b=>b.children==="Remove sample books"));
assert.ok(JSON.stringify(panel).includes("Removed 2 sample books."));
console.log("Sample cleanup appears only when needed and disappears after removal.");
const playable=find(panel,n=>n.props?.book?.offline===true);
const unavailable=find(panel,n=>n.props?.book?.offline===false);
const remoteCard=unavailable.type(unavailable.props);
assert.ok(JSON.stringify(playable.type(playable.props)).includes("Resume · 65%"));
const downloadIcon=n=>n.props?.["aria-label"]==="Download";
assert.ok(!find(remoteCard,n=>n.props?.onClick));
assert.equal(find(remoteCard,downloadIcon).props.disabled,true);
assert.ok(!find(playable.type(playable.props),downloadIcon));
console.log("Disabled download icon only appears on books without local audio.");
audible=true;
panel=await loadPage();
const remote=find(panel,n=>n.props?.book?.offline===false);
const downloadRow=remote.type(remote.props);
const downloadButton=find(downloadRow,n=>n.props?.onOKActionDescription==="Download");
assert.equal(downloadButton.props.disabled,false);
assert.ok(!find(downloadRow,n=>n.props?.onOKActionDescription==="Remove download"));
// Hold the download open so the live progress bar is visible mid-flight.
window.setInterval=fn=>{fn();return 0;};
window.clearInterval=()=>{};
let finishDownload;bookGate=new Promise(r=>finishDownload=r);
progressBytes=1228800; // 40% of the 96-second fake book's estimated total
const click=downloadButton.props.onClick();
await new Promise(r=>setTimeout(r,5));
assert.ok(calls.some(c=>c[0]==="download_progress"));
const mid=render();
compactMemory=find(mid,n=>n.props?.compact===true);
assert.ok(compactMemory);
const bar=find(mid,n=>n.type==="bar");
assert.ok(bar);
assert.equal(bar.props.nProgress,40);
assert.ok(JSON.stringify(mid).includes("Downloading Cached ·"));
assert.ok(JSON.stringify(mid).includes("40%"));
finishDownload("");
bookGate=null;
await click;
assert.deepEqual(calls.filter(c=>c[0]==="download_book").at(-1),["download_book","cache"]);
assert.ok(JSON.stringify(render()).includes("Downloaded Cached to Music/Libation/Books."));
assert.ok(!find(render(),n=>n.type==="bar"));
panel=await loadPage();
assert.deepEqual(firstRequest(),["library_page","Reader","author",true,0,true]);
audible=false;
console.log("Audible download button requests one book and refreshes the local scan.");
const trashIcon=n=>n.props?.onOKActionDescription==="Remove download";
assert.ok(!find(remoteCard,trashIcon));
const trash=find(playable.type(playable.props),trashIcon);
assert.equal(trash.props.disabled,false);
trash.props.onClick();
assert.equal(render().props.title,"Remove download?");
buttons(render()).find(b=>b.children==="Cancel").onClick();
assert.equal(render().props.title,"My Library");
assert.ok(!calls.some(c=>c[0]==="remove_local"));
// With a player open, removal explains itself instead of silently doing nothing.
view.props.running=true;
panel=await loadPage();
const held=find(panel,n=>n.props?.book?.offline===true);
view.props.player={session:"live",status:"Playing",bookPosition:42,bookLength:100};
held.props.book.session="live";
function currentCard(){
  const row=find(render(),n=>n.props?.book?.id==="opaque");
  return find(row.type(row.props),n=>n.props?.className==="bookside-card").props;
}
assert.equal(currentCard().disabled,false);
assert.match(currentCard()["aria-label"],/Pause · 42%/);
await currentCard().onClick();
assert.deepEqual(calls.at(-1),["library_transport","live","pause"]);
view.props.player.status="Paused";
assert.match(currentCard()["aria-label"],/Resume · 42%/);
await currentCard().onClick();
assert.deepEqual(calls.at(-1),["library_transport","live","play"]);
view.props.player.session="different";
assert.equal(currentCard().disabled,false);
shelveGate="Could not save bookmark";
await currentCard().onClick();
assert.deepEqual(calls.at(-1),["shelve_for_switch","different","opaque"]);
assert.ok(JSON.stringify(render()).includes("Could not save bookmark"));
let bookmarked,opened;
shelveGate=new Promise(resolve=>{bookmarked=resolve;});
playGate=new Promise(resolve=>{opened=resolve;});
const switching=currentCard().onClick();
assert.ok(currentCard().disabled&&currentCard()["aria-busy"]);
assert.match(currentCard()["aria-label"],/Placing your bookmark…/);
assert.equal(calls.at(-1)[0],"shelve_for_switch");
bookmarked("");
await new Promise(resolve=>setImmediate(resolve));
assert.deepEqual(calls.at(-1),["play_local","opaque"]);
assert.match(currentCard()["aria-label"],/Entering a new world…/);
opened("File unavailable");
await switching;
assert.ok(!currentCard()["aria-busy"]);
assert.ok(JSON.stringify(render()).includes("File unavailable"));
playGate=null;
console.log("Library switch phases, bookmark failure and recovery passed.");
const blocked=find(held.type(held.props),trashIcon);
assert.equal(blocked.props.disabled,false);
blocked.props.onClick();
assert.equal(render().props.title,"Remove download?");
assert.ok(JSON.stringify(render()).includes("Stop or close the player before removing a download."));
assert.equal(buttons(render()).find(b=>b.children==="Move to Trash").disabled,true);
buttons(render()).find(b=>b.children==="Cancel").onClick();
assert.equal(render().props.title,"My Library");
assert.ok(!calls.some(c=>c[0]==="remove_local"));
view.props.running=false;
panel=await loadPage();
trash.props.onClick();
await buttons(render()).find(b=>b.children==="Move to Trash").onClick();
assert.deepEqual(calls.at(-1),["remove_local","opaque"]);
assert.equal(render().props.title,"My Library");
console.log("Only downloaded books offer removal, with explicit confirmation.");
panel=await loadPage();
const card=find(playable.type(playable.props),n=>n.props?.onClick);
assert.match(card.props["aria-label"],/Resume · 65%/);
let finishPlay;
playGate=new Promise(resolve=>{finishPlay=resolve;});
const openingClick=card.props.onClick();
const loadingRow=find(render(),n=>n.props?.book?.id==="opaque");
const loadingCard=find(loadingRow.type(loadingRow.props),n=>n.props?.className==="bookside-card");
assert.ok(loadingCard.props.disabled);
assert.ok(loadingCard.props["aria-busy"]);
assert.match(loadingCard.props["aria-label"],/Entering a new world…/);
assert.ok(find(loadingCard,n=>n.props?.className==="bookside-opening"));
assert.equal(find(render(),n=>n.props?.book?.id==="cache").props.opening,false);
finishPlay("Playback unavailable");
await openingClick;
assert.equal(find(render(),n=>n.props?.book?.id==="opaque").props.opening,false);
assert.ok(JSON.stringify(render()).includes("Playback unavailable"));
playGate=null;
console.log("In-card opening state, other rows and recovery passed.");
await card.props.onClick();
assert.deepEqual(calls.at(-1),["play_local","opaque"]);
assert.equal(browsing,false);
SP_REACT.useEffect=oldEffect;SP_REACT.useRef=oldRef;window.setTimeout=oldTimer; }
SP_REACT.useState=normal;
state={...state,offline:true,active:true,status:"Playing"};
assert.ok(!buttons(book.content.type()).some(b=>/Steam shortcut|Close player/.test(b.children)));
await press("Stop offline playback");
assert.deepEqual(calls.at(-1),["control","closeOffline"]);
console.log("Offline scan, selection and isolated stop passed.");
state={...state,offline:true,active:true};
state={...state,chapter:"A Long Road Home",author:"Reader",position:61,length:303,saved:false,speed:15,chapterLeft:162,bookLeft:4800};
const standalone=book.content.type();
assert.ok(find(standalone,n=>n.props?.children==="A Long Road Home"));
assert.ok(find(standalone,n=>n.props?.children==="Reader"));
assert.ok(JSON.stringify(standalone).includes("02:42"));
assert.ok(JSON.stringify(standalone).includes("1:20:00"));
const speedButton=label=>find(book.content.type(),n=>n.props?.["aria-label"]===label);
for(const [label,value] of [["Slower",14],["Faster",16],["Reset speed",10]]){
  await speedButton(label).props.onClick();
  assert.deepEqual(calls.at(-1),["control","speed "+value]);
}
state.speed=20;assert.ok(speedButton("Faster").props.disabled);
state.speed=5;assert.ok(speedButton("Slower").props.disabled);
state.speedAvailable=false;assert.ok(!speedButton("Faster"));
assert.ok(find(standalone,n=>n.props?.children==="Progress not saved"));
assert.ok(!JSON.stringify(standalone).includes("Offline · Bookside"));
assert.ok(find(standalone,n=>n.props?.["aria-label"]==="Rewind 30 seconds"));
assert.ok(!JSON.stringify(standalone).includes("Install and apply template"));
console.log("Standalone player controls without Unabridged passed.");
state={...state,active:false,offline:false,ram:null};
const prompts=[];
window.DeckyBackend={call:async(...args)=>prompts.push(args)};
updateReply={message:"No newer beta."};
await press("Check for updates");
assert.equal(prompts.length,0);
const hash="a".repeat(64);
const version="0.8.0-alpha.16";
updateReply={message:"Available",version,hash};
state={...state,active:true,offline:true,ram:80,status:"Playing"};
const updateButton=label=>buttons(book.content.type()).find(b=>b.children===label);
assert.equal(updateButton("Check for updates").disabled,false);
await press("Check for updates");
assert.deepEqual(calls.at(-1),["check_update"]);
assert.ok(checkTools().includes("Install "+version));
assert.equal(prompts.length,0);
assert.equal(updateButton("Install "+version).disabled,true);
assert.equal(updateButton("Stop offline playback").disabled,false);
state={...state,status:"Paused"};
assert.equal(updateButton("Check for updates").disabled,false);
assert.equal(updateButton("Install "+version).disabled,true);
state={...state,active:false,offline:false,ram:null};
assert.equal(updateButton("Install "+version).disabled,false);
updateReply={...updateReply,file:"file:///tmp/untrusted.zip"};
await press("Install "+version);
assert.deepEqual(calls.at(-1),["prepare_update",version,hash]);
assert.equal(prompts.length,0);
updateReply.file="file:///run/user/1000/Bookside-"+hash+".zip";
updateReply.version="0.8.0-alpha.17";
await press("Install "+version);
assert.equal(prompts.length,0);
updateReply.version=version;
await press("Install "+version);
assert.deepEqual(prompts,[["utilities/install_plugin",updateReply.file,"Bookside",version,hash,2]]);
console.log("Check while listening, separate idle install, offer change and invalid path checks passed.");
let compatNotice={at:"",msg:""};
SP_REACT.useState=v=>v?.at===""?[compatNotice,t=>compatNotice=t]:normal(v);
const labels=()=>buttons(book.content.type()).map(b=>b.children);
await press("Performance & settings");
assert.deepEqual(calls.at(-1),["control","check"]);
assert.ok(!labels().some(s=>/TPM|local vault|service setup|Audible US shortcut/i.test(s)));
assert.ok(!calls.some(([name])=>name==="vault"));
const monitor=find(book.content.type(),n=>n.type===compactMemory.type);
assert.ok(monitor);
assert.ok(checkTools().includes("Hide Performance & settings"));
assert.equal(monitor.type(monitor.props).type,"div");
const compatHooks=SP_REACT.useState;
SP_REACT.useState=()=>[{cpu:4.6,player:256,backend:48,service:1536},()=>{}];
const memoryText=JSON.stringify(monitor.type(monitor.props));
assert.ok(["4.6%","256 MiB","48 MiB","1.50 GiB"].every(x=>memoryText.includes(x)));
assert.ok(JSON.stringify(compactMemory.type(compactMemory.props)).includes("1.50 GiB"));
SP_REACT.useState=()=>[{player:0,backend:null,service:0},()=>{}];
const inactiveText=JSON.stringify(monitor.type(monitor.props));
assert.ok(inactiveText.includes("Idle")&&inactiveText.includes("—"));
SP_REACT.useState=compatHooks;
{
  const saved={...SP_REACT};
  const originalObserver=globalThis.IntersectionObserver;
  let visibility,intersection,cleanup;
  const doc={hidden:false,addEventListener:(_,fn)=>visibility=fn,removeEventListener:()=>visibility=null};
  const originalTimeout=window.setTimeout,originalClear=window.clearTimeout;
  let scheduled;
  window.setTimeout=fn=>{scheduled=fn;return 1;};
  window.clearTimeout=()=>scheduled=null;
  globalThis.IntersectionObserver=class{
    constructor(cb){intersection=cb;}
    observe(){}
    disconnect(){intersection=null;}
  };
  SP_REACT.useRef=()=>({current:{ownerDocument:doc}});
  SP_REACT.useEffect=fn=>{cleanup=fn();};
  for(const component of [monitor,compactMemory]){
    const count=()=>calls.filter(c=>["memory_usage","service_memory"].includes(c[0])).length;
    const before=count();
    component.type(component.props);
    assert.equal(count(),before);
    intersection([{isIntersecting:true}]);
    await Promise.resolve();
    assert.equal(calls.at(-1)[0],component===monitor?"memory_usage":"service_memory");
    assert.ok(scheduled);
    doc.hidden=true;await visibility();
    assert.equal(scheduled,null);
    doc.hidden=false;await visibility();
    assert.ok(scheduled);
    intersection([{isIntersecting:false}]);
    assert.equal(scheduled,null);
    await visibility();
    assert.equal(count(),before+2);
    cleanup();
    assert.ok(!visibility&&!intersection&&!scheduled);
  }
  Object.assign(SP_REACT,saved);
  globalThis.IntersectionObserver=originalObserver;
  window.setTimeout=originalTimeout;window.clearTimeout=originalClear;
}
console.log("Performance sampling stops when hidden, scrolled away or closed. Download polling is service-only.");
console.log("Compatibility skips legacy tests and vault access. Audible setup is only offered for a missing launcher.");
await press("Hide Performance & settings");
assert.ok(!find(book.content.type(),n=>n.type===monitor.type||n.props?.title==="Player performance"));
await press("Performance & settings");
compatNotice.msg="Library migration available";
await press("Create library migration shortcut");
assert.deepEqual(calls.at(-1),["control","import"]);
await press("Hide Performance & settings");
state={...state,active:true,offline:true};
compatNotice={at:"compat",msg:""};
assert.ok(!labels().includes("Test Bluetooth bridge"));
compatNotice.msg="Bluetooth bridge available";
assert.ok(labels().includes("Test Bluetooth bridge"));
await press("Test Bluetooth bridge");
assert.deepEqual(calls.at(-1),["control","testBridge"]);
console.log("Temporary Bluetooth bridge offered for an idle proxy only.");
state={...state,playAsToggle:false};
const playSetting=()=>find(book.content.type(),node=>node.props?.label==="Play as toggle");
assert.equal(playSetting().props.checked,false);
await playSetting().props.onChange(true);
assert.deepEqual(calls.at(-1),["control","enablePlayToggle"]);
state.playAsToggle=true;
await playSetting().props.onChange(false);
assert.deepEqual(calls.at(-1),["control","disablePlayToggle"]);
state.offline=false;
assert.ok(!playSetting());
console.log("Play as toggle is scoped to local playback and supports both choices.");
state={...state,offline:true,autoBridge:false};
const bridgeSetting=()=>find(book.content.type(),node=>node.props?.label==="Auto-start Bluetooth bridge");
assert.equal(bridgeSetting().props.checked,false);
await bridgeSetting().props.onChange(true);
assert.deepEqual(calls.at(-1),["control","enableAutoBridge"]);
state.autoBridge=true;
await bridgeSetting().props.onChange(false);
assert.deepEqual(calls.at(-1),["control","disableAutoBridge"]);
state.offline=false;
assert.ok(!bridgeSetting());
console.log("Auto-start Bluetooth bridge setting passed.");
state={...state,offline:true,syncNote:"Audible · position confirmed"};
assert.ok(find(book.content.type(),node=>node.props?.children===state.syncNote));
console.log("Audible sync status visible.");
state={...state,offline:true,active:true,canSync:true,syncBusy:false,status:"Paused"};
const manualSync=()=>find(book.content.type(),n=>n.props?.["aria-label"]==="Sync now");
assert.equal(manualSync().props.disabled,false);
assert.equal(manualSync().props.style.flex,"0 0 42px");
assert.deepEqual(playbackRow().map(b=>b.props["aria-label"]),["Rewind 30 seconds","Play","Forward 30 seconds"]);
assert.equal(manualSync().props.onOKActionDescription,"Sync now");
await manualSync().props.onClick();
assert.deepEqual(calls.at(-1),["control","syncNow"]);
state.syncBusy=true;
assert.ok(manualSync().props.disabled);
state.canSync=false;
state.syncBusy=false;
assert.equal(manualSync().props.disabled,false);
await manualSync().props.onClick();
assert.deepEqual(calls.at(-1),["control","syncNow"]);
state.offline=false;
assert.ok(!manualSync());
console.log("Sync now button, eligibility and busy state passed.");
