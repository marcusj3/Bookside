import {palette,homeStyles} from "./theme";
import {libraryStyles} from "./libraryStyles";
import {Book,LibrarySort,sortOptions,sections} from "./library";
import {TextField,ToggleField,Button,Focusable,ButtonItem,PanelSection,PanelSectionRow,ProgressBar,SliderField,Dropdown,Router} from "@decky/ui";
import {callable,definePlugin} from "@decky/api";
import {useEffect,useRef,useState} from "react";
import {FaStop,FaChevronRight,FaUndo,FaTachometerAlt,FaArrowLeft,FaSyncAlt,FaHdd,FaCloud,FaChevronDown,FaHeadphones,FaBookOpen,FaPause,FaPlay} from "react-icons/fa";

type State={session?:string,bookPosition?:number,bookLength?:number,speed?:number,speedAvailable?:boolean,chapterLeft?:number,bookLeft?:number,canSync?:boolean,syncBusy?:boolean,syncNote?:string,autoBridge?:boolean,playAsToggle?:boolean,offline?:boolean,mix?:Mix,status:string,
  active:boolean,art:string,image?:string,position?:number,
  length?:number,book?:string,chapter?:string,saved?:boolean,author?:string};
const status=callable<[known:string],State>("status");
const libraryTransport=callable<[string,string],string>("library_transport");
const control=callable<[action:string],string>("control");
type Update={message:string,file?:string,hash?:string,version?:string};
const checkUpdate=callable<[],Update>("check_update");
const prepareUpdate=callable<[version:string,digest:string],Update>("prepare_update");
// Remember the signed offer when Quick Access closes. Installation rechecks it.
let lastOffer:Update={message:""};
async function installBeta(offer:Update){
  if(!offer.version||!offer.hash)return "Check for updates first.";
  const backend=(window as any).DeckyBackend;
  if(typeof backend?.call!=="function")return "Update Decky Loader to use in-panel installation.";
  const result=await prepareUpdate(offer.version,offer.hash);
  if(!result.file)return result.message;
  if(result.version!==offer.version||result.hash!==offer.hash||!/^[a-f0-9]{64}$/.test(result.hash)||
    !/^file:\/\/\/run\/user\/\d+\/Bookside-[a-f0-9]{64}\.zip$/.test(result.file)||
    !result.file.endsWith(result.hash+".zip"))return "Invalid update. Nothing installed.";
  // Decky Loader's install prompt uses InstallType.UPDATE (2).
  await backend.call("utilities/install_plugin",result.file,"Bookside",result.version,result.hash,2);
  return result.message;
}

const removeLocal=callable<[book:string],string>("remove_local");
const downloadBook=callable<[book:string],string>("download_book");
const downloadBytes=callable<[],number|null>("download_progress");
const shelve=callable<[session:string,book:string],string>("shelve_for_switch");
const playLocal=callable<[book:string],string>("play_local");
const title="Bookside";
function clock(sec:number){
  const minutes=Math.floor(sec/60);
  return (minutes>=60?Math.floor(minutes/60)+":":"")+String(minutes%60).padStart(2,"0")+":"+String(sec%60).padStart(2,"0");
}
const style={fontSize:13,lineHeight:1.45,whiteSpace:"pre-line" as const,overflowWrap:"anywhere" as const};
const line={display:"flex",justifyContent:"space-between",gap:8};
const accent=palette.accent;
const transport={display:"flex",alignItems:"center",justifyContent:"center",flex:"1 1 0",
  minWidth:0,height:50,padding:0,background:"transparent",border:"none",boxShadow:"none",color:"inherit"};
function SpeedIcon({plus=false}:{plus?:boolean}){
  return <svg viewBox="0 0 16 16" width={16} height={16} aria-hidden="true">
    <path d={plus?"M2 8h12 M8 2v12":"M2 8h12"} stroke="currentColor" strokeWidth={1.6} strokeLinecap="round"/>
  </svg>;
}
function SyncIcon(){
  return <svg viewBox="0 0 32 32" width={24} height={24} fill="none" stroke="currentColor"
      strokeWidth={2.2} strokeLinecap="square" strokeLinejoin="miter" aria-hidden="true">
    <path d="M4 15a12 12 0 0 1 21.5-6L26 10M19 10h7V3"/>
    <path d="M28 17a12 12 0 0 1-21.5 6L6 22M13 22H6v7"/>
  </svg>;
}
function SkipIcon({forward=false}:{forward?:boolean}){
  return <svg viewBox="0 0 40 40" width={40} height={40} aria-hidden="true">
    <path d="M 5 26.9 A 16.5 16.5 0 1 0 3.5 20.5 M 0.9 16.9 L 3.5 20.5 L 7.4 17.5"
      transform={forward?"translate(40 0) scale(-1 1)":undefined}
      fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round"/>
    <text x="20" y="25.5" textAnchor="middle" fontSize="15" fontWeight="600" fill="currentColor">30</text>
  </svg>;
}
const panel={background:palette.card,borderRadius:8,padding:12};
const empty:State={status:"Checking…",active:false,art:""};
type AudioSource={volume:number,key:string,name:string,binary:string,game:boolean,app:string};
type Mix={bookVolume?:number|null,position:number,selected:string,options:AudioSource[],error:string};
const resetMix=callable<[game:string],string>("reset_mix");
const balance=callable<[game:string,position:number],string>("balance");
function pickGame(mix:Mix){
  if(mix.options.some(o=>o.key===mix.selected))return mix.selected;
  const clean=(s:string)=>s.toLowerCase().replace(/\.exe$/,"").replace(/[^a-z0-9]/g,"");
  try{
    const steam=Router?.MainRunningApp;
    const name=clean(steam?.display_name||"");
    const matches=mix.options.filter(o=>
      (steam?.appid&&o.app===String(steam.appid))||
      (name.length>=3&&(clean(o.name)===name||clean(o.binary)===name)));
    if(matches.length===1)return matches[0].key;
  }catch{/* Steam's current app is optional. */}
  const games=mix.options.filter(o=>o.game);
  return games.length===1?games[0].key:"";
}

type Adjustment={kind:"balance"|"book"|"game"|"reset",game:string,value:number,saveKey?:string};
const volume=callable<[side:string,game:string,value:number],string>("volume");
function memoryKey(option?:AudioSource){
  if(!option)return "";
  let id=option.app;
  try{
    const steam=Router?.MainRunningApp;
    if(!id&&steam?.appid&&steam.display_name.toLowerCase()===option.name.toLowerCase())id=String(steam.appid);
  }catch{/* Missing Steam metadata is fine. */}
  return /^[1-9]\d*$/.test(id)?"bookside.game.level."+id:"";
}
function remembered(key:string){
  try{
    const raw=key&&window.localStorage.getItem(key);
    if(raw&&/^\d+$/.test(raw)&&Number(raw)<=100)return Number(raw);
  }catch{/* Storage may be disabled. */}
  return null;
}
function action(label:string,click:()=>void,disabled=false,kind="",caption=label){
  return <Button className={"bookside-action "+kind} aria-label={label} onOKActionDescription={label}
    disabled={disabled} onClick={click}>
    {kind==="primary"?<FaBookOpen/>:kind==="secondary"?<FaStop size={11}/>:
      kind==="reset"?<FaUndo size={12}/>:kind==="check"||kind==="hideCheck"?<FaTachometerAlt/>:<FaSyncAlt size={13}/>}
    <span style={{flex:1}}>{caption}</span>
    {kind==="primary"&&<FaChevronRight size={12}/>}
    {(kind==="check"||kind==="hideCheck")&&<FaChevronDown size={11} style={{transform:kind==="check"?"none":"rotate(180deg)"}}/>}
  </Button>;
}
function Mixer({mix}:{mix:Mix}){
  const [position,move]=useState(mix.position);
  const [source,select]=useState(pickGame(mix));
  const [bookLevel,book]=useState(mix.bookVolume??0);
  const [gameLevel,game]=useState(mix.options.find(o=>o.key===source)?.volume??0);
  const [error,warn]=useState("");
  const queue=useRef<Adjustment[]>([]);
  const busy=useRef(false);
  const lastChange=useRef(0);
  const alive=useRef(true);
  useEffect(()=>{alive.current=true;return ()=>{alive.current=false;};},[]);
  useEffect(()=>{
    if(busy.current||Date.now()-lastChange.current<1000)return;
    const key=pickGame(mix);
    move(mix.position);
    select(key);
    book(mix.bookVolume??0);
    game(mix.options.find(o=>o.key===key)?.volume??0);
  },[mix]);
  const selected=mix.options.find(o=>o.key===source);
  const ready=!!selected&&mix.bookVolume!=null&&!mix.error;
  const saveKey=memoryKey(selected);
  const saved=remembered(saveKey);
  // Coalesce repeated touches on one thumb without dropping edits to other sliders.
  async function apply(kind:Adjustment["kind"],value:number,key=source){
    if(!Number.isFinite(value))return;
    const next=Math.round(Math.min(100,Math.max(0,value)));
    if(kind==="reset"){
      move(50);
      book(100);
      game(100);
    }else if(kind==="balance"){
      move(next);
      if(key!==source){
        select(key);
        game(mix.options.find(o=>o.key===key)?.volume??0);
      }
    }else if(kind==="book")book(next);
    else game(next);
    warn("");
    const tail=queue.current[queue.current.length-1];
    if(tail?.kind===kind&&tail.game===key)tail.value=next;
    else queue.current.push({kind,game:key,value:next,saveKey:kind==="game"||kind==="reset"?saveKey:""});
    if(busy.current)return;
    busy.current=true;
    try{
      while(queue.current.length){
        const r=queue.current.shift()!;
        const message=r.kind==="reset"?await resetMix(r.game):r.kind==="balance"?await balance(r.game,r.value):await volume(r.kind,r.game,r.value);
        if(!message&&r.saveKey){
          try{window.localStorage.setItem(r.saveKey,String(r.value));}catch{/* Mixer works without saved preferences. */}
        }
        if(message&&alive.current)warn(message);
        await new Promise(resolve=>window.setTimeout(resolve,70));
      }
    }catch{
      queue.current=[];
      if(alive.current)warn("Mixer disconnected. Reopen Bookside.");
    }finally{lastChange.current=Date.now();busy.current=false;}
  }
  // Center keeps both streams at their individual levels.
  const right=Math.round(position);
  const left=100-right;
  const options=mix.options.map(o=>({
    data:o.key,label:mix.options.filter(x=>x.name===o.name).length>1?o.name+" · #"+o.key.split(":")[0]:o.name
  }));
  const hint=error||mix.error;
  const atDefaults=position===50&&bookLevel===100&&gameLevel===100;
  const labelStyle={...line,width:"100%",fontSize:14,fontWeight:600,alignItems:"center"};
  function level(kind:"book"|"game",value:number,enabled:boolean){
    const isBook=kind==="book";
    return <PanelSectionRow>
      <SliderField className="bookside-level" layout="below" min={0} max={100} step={1} minimumDpadGranularity={5}
        value={value} showValue={false} disabled={!enabled} bottomSeparator="none"
        label={<div style={labelStyle}>
          <span><span style={{fontSize:13}}>{isBook?"📖":"🎮"}</span> {isBook?"Book":"Game"} volume</span>
          <span style={{color:isBook?accent:"#ffd197"}}>{enabled?value+"%":"—"}</span>
        </div>}
        onChange={v=>{if(enabled)void apply(kind,v);}}/>
    </PanelSectionRow>;
  }
  return <>
    <PanelSectionRow>
      <SliderField className="bookside-level" layout="below" min={0} max={100} step={1} minimumDpadGranularity={5}
        resetValue={50} value={position} showValue={false} disabled={!ready} bottomSeparator="none"
        label={<div style={labelStyle}>
          <span style={{color:accent}}>📖 {ready?left+"%":"—"}</span>
          <span>Balance</span>
          <span style={{color:"#ffd197"}}>{ready?right+"%":"—"} 🎮</span>
        </div>}
        onChange={v=>{if(ready)void apply("balance",v);}}/>
    </PanelSectionRow>
    {level("book",bookLevel,mix.bookVolume!=null)}
    {level("game",gameLevel,!!selected)}
    <PanelSectionRow>
      <div className="bookside-reset">
        {action("Reset balance",()=>{if(ready&&!atDefaults)void apply("reset",100);},!ready||atDefaults,"reset")}
      </div>
    </PanelSectionRow>
    <PanelSectionRow>
      <div className="bookside-source">
        {options.length?<><span>Game audio</span>
          <div className="bookside-picker">
            <Dropdown menuLabel="Choose game audio" rgOptions={options}
              strDefaultLabel="Choose a source" selectedOption={selected?.key}
              renderButtonValue={value=><span className="bookside-source-name">{value}</span>}
              onChange={option=>{if(option.data!==source)void apply("balance",50,option.data);}}/>
          </div>
        </>:<span role="status">No game audio detected</span>}
      </div>
    </PanelSectionRow>
    {hint&&<PanelSectionRow><div style={{...style,color:"#ffd197"}}>{hint}</div></PanelSectionRow>}
    {selected&&saved!=null&&saved!==gameLevel&&!busy.current&&<PanelSectionRow>
      {action("Recall game volume · "+saved+"%",()=>apply("game",saved),false,"reset")}
    </PanelSectionRow>}
  </>;
}

const removeSamples=callable<[],string>("remove_samples");
const syncAudible=callable<[],string>("refresh_audible");
type CoverStatus={total:number,done:number,failed:number,bytes:number,running:boolean};
const coverStatus=callable<[],CoverStatus|null>("cover_status");
type Page={covers?:CoverStatus,needsAudibleShortcut?:boolean,audible?:boolean,audibleCount?:number,samples?:number,items:Book[],total:number,nextOffset:number|null};
const libraryPage=callable<[query:string,sort:string,offline:boolean,offset:number,refresh:boolean],Page>("library_page");
const libraryCover=callable<[book:string],string>("library_cover");

function BookRow({book,playback,opening,shelving,refreshArt,byline,disabled,busy,play,remove,download}:{book:Book,playback?:State,opening:boolean,shelving:boolean,refreshArt:boolean,byline:string,disabled:boolean,busy:boolean,remove:()=>void,play:()=>Promise<void>,download?:()=>void}){
  const [image,setImage]=useState("");
  const anchor=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    let live=true;
    const load=()=>libraryCover(book.id).then(src=>{if(live)setImage(src);}).catch(()=>{});
    if(!anchor.current||typeof IntersectionObserver==="undefined"){
      load();
      return ()=>{live=false;};
    }
    const observer=new IntersectionObserver(entries=>{
      if(entries.some(entry=>entry.isIntersecting)){
        observer.disconnect();
        if(live)load();
      }
    },{rootMargin:"240px"});
    observer.observe(anchor.current);
    return ()=>{live=false;observer.disconnect();};
  },[book.id,refreshArt]);
  const playing=playback?.status==="Playing";
  const position=playback?.bookPosition??book.resume;
  const duration=playback?.bookLength||book.duration;
  const pct=!playback&&book.finished?100:duration?Math.min(99,Math.floor(100*position/duration)):0;
  const action=playing?"Pause":playback||book.resume?"Resume":"Play";
  const label=opening?(shelving?"Placing your bookmark…":"Entering a new world…"):!book.offline?"Not downloaded":!playback&&book.finished?"Finished":
    action==="Play"?"Play offline":action+(duration?" · "+(pct?pct+"%":position?"<1%":"0%"):"");
  const square={width:50,height:50,borderRadius:6,flexShrink:0};
  const card=<div ref={anchor} style={{...style,display:"flex",gap:10,alignItems:"center",textAlign:"left",whiteSpace:"normal"}}>
    {image?<img style={square} src={image} alt=""/>:
      <div style={{...square,display:"grid",placeItems:"center",background:"linear-gradient(135deg,#52436f,#202946)",color:"#e5ddff"}}><FaBookOpen size={22}/></div>}
    <div style={{flex:1,minWidth:0}}>
      <div style={{fontSize:14,lineHeight:1.3,fontWeight:600,display:"-webkit-box",WebkitBoxOrient:"vertical",WebkitLineClamp:2,overflow:"hidden"}}>{book.title}</div>
      {byline&&<div style={{color:"var(--bs-muted)",fontSize:12,whiteSpace:"nowrap",overflow:"hidden",textOverflow:"ellipsis"}}>{byline}</div>}
      <div style={{fontSize:12,color:book.offline?accent:"var(--bs-muted)",marginTop:2}}>{opening?<span className="bookside-opening" role="status"><i aria-hidden="true"/>{label}</span>:
        <>{playing?<FaPause size={9}/>:book.offline&&(playback||!book.finished)&&<FaPlay size={9}/>} {label}</>}</div>
      {!!pct&&<div style={{background:palette.track,marginTop:5,height:3,overflow:"hidden",borderRadius:2}}>
        <div style={{height:3,background:accent,width:pct+"%"}}/>
      </div>}
    </div>
    {!book.offline&&!download&&<button type="button" disabled aria-label="Download" style={{
      display:"grid",placeItems:"center",flex:"0 0 36px",height:36,padding:0,
      background:"transparent",border:0,color:"inherit"
    }}>
      <svg viewBox="0 0 24 24" width={24} height={24} fill="none" stroke="currentColor"
        strokeWidth={2.8} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M12 2v13m-6-6 6 6 6-6M2 18v1a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-1"/>
      </svg>
    </button>}
  </div>;
  return <div className="bookside-book">{book.offline?
    <Focusable flow-children="horizontal" style={{display:"flex",alignItems:"center"}}>
    <Button className="bookside-card" aria-busy={opening} style={{flex:1,minWidth:0,padding:8,height:"auto"}} disabled={disabled} onClick={play}
      aria-label={[book.title,book.author,label].filter(Boolean).join(", ")} onOKActionDescription={opening?label:action}>{card}</Button>
    <Button className="bookside-trash" style={{display:"flex",alignItems:"center",justifyContent:"center",
        flex:"0 0 40px",width:40,minWidth:0,height:40,minHeight:0,marginRight:6,padding:0}} disabled={busy} onClick={remove}
      aria-label={"Remove download for "+book.title} onOKActionDescription="Remove download">
      <svg viewBox="0 0 24 24" width={20} height={20} fill="none" stroke="currentColor"
        strokeWidth={1.7} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M8 5V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v1M5 8v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8M9 11v8m3-8v8m3-8v8"/>
        <rect x={3} y={5} width={18} height={3} rx={1.5}/>
      </svg>
    </Button>
    </Focusable>:
    download?
    <Focusable flow-children="horizontal" style={{display:"flex",alignItems:"center"}}>
    <div className="bookside-cached">{card}</div>
    <Button className="bookside-download" style={{...transport,flex:"0 0 44px",height:44,marginRight:4}} disabled={busy} onClick={download}
      aria-label={"Download "+book.title} onOKActionDescription="Download">
      <svg viewBox="0 0 24 24" width={23} height={23} fill="none" stroke="currentColor"
        strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M12 3v12m-6-6 6 6 6-6M3 19v1a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-1"/>
      </svg>
    </Button>
    </Focusable>:
    <Focusable tabIndex={0} className="bookside-cached">{card}</Focusable>}</div>;
}

type MemoryReading={cpu:number|null,player:number|null,backend:number|null,service:number|null};
const serviceMemory=callable<[],number|null>("service_memory");
const memoryUsage=callable<[],MemoryReading>("memory_usage");

function MemoryMonitor({compact=false}:{compact?:boolean}){
  const [reading,setReading]=useState<Partial<MemoryReading>>();
  const target=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    const node=target.current;
    if(!node)return;
    const doc=node.ownerDocument;
    let visible=false,live=true,inFlight=false,timer=0;
    async function poll(){
      window.clearTimeout(timer);
      if(!live||!visible||doc.hidden||inFlight)return;
      inFlight=true;
      try{
        const next=compact?{service:await serviceMemory()}:await memoryUsage();
        if(live)setReading(next);
      }catch{if(live)setReading(undefined);}
      finally{inFlight=false;}
      if(live&&visible&&!doc.hidden)timer=window.setTimeout(poll,3000);
    }
    const observer=new IntersectionObserver(([entry])=>{
      visible=entry.isIntersecting;
      void poll();
    });
    observer.observe(node);
    doc.addEventListener("visibilitychange",poll);
    return ()=>{
      live=false;
      observer.disconnect();
      doc.removeEventListener("visibilitychange",poll);
      window.clearTimeout(timer);
    };
  },[compact]);
  function amount(value?:number|null){
    if(value==null)return "—";
    if(value===0)return "Idle";
    return value>=1024?(value/1024).toFixed(2)+" GiB":Math.round(value)+" MiB";
  }
  if(compact)return <div ref={target} style={line}><span>Service RAM</span><b>{amount(reading?.service)}</b></div>;
  return <div ref={target} style={{...panel,...style}}>
    <div style={{...line,color:accent,fontWeight:600}}><span>Performance</span><span>Live · 3s</span></div>
    <div style={line}><span>Player CPU</span><b>{reading?.player===0?"Idle":reading?.cpu==null?"—":reading.cpu.toFixed(1)+"%"}</b></div>
    <div style={line}><span>Player RAM</span><b>{amount(reading?.player)}</b></div>
    <div style={line}><span>Backend RAM</span><b>{amount(reading?.backend)}</b></div>
    <div style={line}><span>Service RAM</span><b>{amount(reading?.service)}</b></div>
    <div style={{opacity:.75,fontSize:12,marginTop:5}}>100% CPU = one logical core. Player and backend include shared memory. Service includes temporary files. Steam UI excluded.</div>
  </div>;
}

const sortKey="bookside.library.sort";
function initialFilter(){
  let sort:LibrarySort="continue";
  try{
    const saved=window.localStorage.getItem(sortKey);
    if(saved==="title"||saved==="author"||saved==="series")sort=saved;
  }catch{} // The view still works if Steam storage is unavailable.
  return {query:"",sort,offline:false,revision:0};
}

function Library({running,back,started,player,refreshPlayer}:{player:State,refreshPlayer:()=>void,running:boolean,back:()=>void,started:()=>void}){
  const [filter,setFilter]=useState(initialFilter);
  const [collapsed,collapse]=useState<string[]>([]);
  const [opened,openSeries]=useState<string>();
  const [page,setPage]=useState<Page>();
  const [message,say]=useState("");
  const [busy,setBusy]=useState(false);
  const [removing,selectRemoval]=useState<Book>();
  const [downloading,selectDownload]=useState<Book>();
  const [staged,setStaged]=useState<number|null>(null);
  const scanned=useRef(-1);
  const [refreshOpen,showRefresh]=useState(false);
  const [opening,setOpening]=useState<{id:string,shelving:boolean}>();
  const {query,sort,offline,revision}=filter;
  function change(patch:Partial<typeof filter>){
    if(opening)return;
    if(patch.sort||patch.query!==undefined||patch.offline!==undefined){collapse([]);openSeries(undefined);}
    showRefresh(false);setPage(undefined);say("");
    setFilter(old=>({...old,...patch}));
  }
  useEffect(()=>{
    let live=true;
    const timer=window.setTimeout(async()=>{
      try{
        const result=await libraryPage(query,sort,offline,0,revision!==scanned.current);
        // Only compact metadata crosses the bridge in batches. Group after
        // joining them so headings and counts never split at a batch boundary.
        while(live&&result.nextOffset!==null){
          const offset=result.nextOffset;
          const batch=await libraryPage(query,sort,offline,offset,false);
          if(batch.total!==result.total||batch.nextOffset!==null&&batch.nextOffset<=offset)throw Error();
          result.items.push(...batch.items);
          result.nextOffset=batch.nextOffset;
        }
        if(result.items.length!==result.total&&live)throw Error();
        if(live){
          scanned.current=revision;setPage(result);
        }
      }catch{if(live)say("Could not read the library. Try Refresh.");}
    },query?200:0);
    return ()=>{live=false;window.clearTimeout(timer);};
  },[filter]);
  const covers=page?.covers;
  useEffect(()=>{
    if(!covers?.running)return;
    let live=true;
    const timer=window.setTimeout(async()=>{
      try{
        const update=await coverStatus();
        if(live)setPage(old=>old?{...old,covers:update??undefined}:old);
      }catch{
        if(live)setPage(old=>old?{...old,covers:undefined}:old);
      }
    },900);
    return ()=>{live=false;window.clearTimeout(timer);};
  },[covers]);
  function chooseSort(value:LibrarySort){
    if(busy||value===sort)return;
    try{window.localStorage.setItem(sortKey,value);}catch{}
    change({sort:value});
  }
  async function createAudibleShortcut(){
    if(busy)return;
    setBusy(true);
    try{
      const result=await control("audible");
      change({});
      say(result);
    }catch{say("Could not create the Desktop shortcut. Try again.");}
    finally{setBusy(false);}
  }
  async function refreshUS(){
    if(busy)return;
    showRefresh(false);setBusy(true);say("Refreshing Audible…");
    try{
      const result=await syncAudible();
      change({revision:revision+1});
      say(result);
    }catch{say("Refresh interrupted. Reopen My Library to check.");}
    finally{setBusy(false);}
  }
  async function cleanup(){
    if(busy)return;
    setBusy(true);
    try{
      say(await removeSamples());
      setPage(old=>old?{...old,samples:0}:old);
    }catch{say("Cleanup unavailable. Refresh and try again.");}
    finally{setBusy(false);}
  }
  async function transport(){
    if(busy||!player.session)return;
    setBusy(true);say("");
    try{
      say(await libraryTransport(player.session,player.status==="Playing"?"pause":"play"));
      refreshPlayer();
    }catch{say("Playback unavailable. Try again.");}
    finally{setBusy(false);}
  }
  async function play(id:string){
    if(busy)return;
    setBusy(true);setOpening({id,shelving:running});say("");
    try{
      if(running){
        const problem=await shelve(player.session||"",id);
        if(problem){say(problem);return;}
        setOpening({id,shelving:false});
      }
      const error=await playLocal(id);
      if(error)say(error);else started();
    }catch{say("Playback unavailable. Refresh and try again.");}
    finally{setOpening(undefined);setBusy(false);if(running)refreshPlayer();}
  }
  const half={flex:1,minWidth:0,padding:"6px 0"};
  async function trash(book:Book){
    if(busy)return;
    // A player holding the file open must close first, but never silently.
    if(running){say("Stop or close the player before removing a download.");selectRemoval(undefined);return;}
    setBusy(true);
    try{
      const error=await removeLocal(book.id);
      change({revision:revision+1});
      say(error||"Moved local audio to Trash.");
    }catch{say("Removal interrupted. Refresh My Library to check.");}
    finally{selectRemoval(undefined);setBusy(false);}
  }
  async function download(book:Book){
    if(busy)return;
    if(running){say("Stop or close the player before downloading.");return;}
    setBusy(true);selectDownload(book);setStaged(null);
    say("Downloading "+book.title+"… This can take several minutes. Keep Bookside loaded.");
    // High quality ≈ 16 KB/s of audio; the service stages the download and
    // the decrypted copy, so a full run moves roughly twice the audio size.
    const expected=Math.max(1,(book.duration||0)*16000*2);
    const ticker=window.setInterval(async()=>{
      try{
        const bytes=await downloadBytes();
        if(bytes!==null){
          setStaged(bytes);
          const gb=(n:number)=>(n/2**30).toFixed(1);
          const share=book.duration?" of ~"+gb(expected)+" GB":"";
          say("Downloading "+book.title+" · "+gb(bytes)+" GB"+share+". Keep Bookside loaded.");
        }
      }catch{}
    },3000);
    try{
      const error=await downloadBook(book.id);
      if(error)say(error);
      else{change({revision:revision+1});say("Downloaded "+book.title+" to Music/Libation/Books.");}
    }catch{say("Download interrupted. Check storage, connection and the Audible US service.");}
    finally{window.clearInterval(ticker);selectDownload(undefined);setStaged(null);setBusy(false);}
  }
  if(removing)return <PanelSection title="Remove download?">
    <PanelSectionRow><div style={style}>
      <b>{removing.title}</b>
      {removing.author&&<div>{removing.author}</div>}
      <p>Move the local audio file to Trash? Your Audible library and saved progress stay intact.</p>
      {running&&<p>Stop or close the player before removing a download.</p>}
      Empty Trash in Desktop Mode to free up space.
    </div></PanelSectionRow>
    <PanelSectionRow><ButtonItem layout="below" disabled={busy} onClick={()=>selectRemoval(undefined)}>Cancel</ButtonItem></PanelSectionRow>
    <PanelSectionRow><ButtonItem layout="below" disabled={busy||running} onClick={()=>trash(removing)}>
      {busy?"Moving…":"Move to Trash"}
    </ButtonItem></PanelSectionRow>
  </PanelSection>;
  const items=page?.items??[];
  const groups=sections(items,sort);
  const active=sort!=="series"?undefined:items.find(b=>b.series&&player.session&&b.session===player.session)??items.reduce<Book|undefined>((last,b)=>
    b.series&&(b.recent||0)>(last?.recent||0)?b:last,undefined);
  const seriesGroups=sort==="series"?groups.flatMap(section=>Array.from(section.groups.values())):[];
  const selected=opened??seriesGroups.find(g=>active&&g.books.includes(active))?.key??
    (query?seriesGroups[0]?.key:undefined);
  const refreshChoices=refreshOpen&&page?.audible;
  function scan(){change({revision:revision+1});}
  return <PanelSection title="My Library">
    <style>{libraryStyles}</style>
    <Focusable className="bookside-library" flow-children="vertical"
      onCancelActionDescription={refreshChoices?"Close refresh options":"Back to player"}
      onCancel={e=>{e.stopPropagation();if(refreshChoices)showRefresh(false);else back();}}>
      <div className="bookside-nav" onBlur={e=>{
        if(e.relatedTarget&&!e.currentTarget.contains(e.relatedTarget))showRefresh(false);
      }}>
        <Focusable className="bookside-nav-row" flow-children="horizontal">
          <Button className="bookside-back" onClick={back} aria-label="Back to player" onOKActionDescription="Back to player">
            <FaArrowLeft size={15} aria-hidden/>Back to player
          </Button>
          <Button className="bookside-refresh" aria-label="Refresh" onOKActionDescription={page?.audible?"Refresh options":"Scan device"}
              aria-expanded={page?.audible?refreshOpen:undefined} disabled={busy}
              onClick={()=>page?.audible?showRefresh(!refreshOpen):scan()}>
            <FaSyncAlt size={13} aria-hidden/>Refresh
            {page?.audible&&<FaChevronDown size={10} aria-hidden style={{transform:refreshOpen?"rotate(180deg)":"none"}}/>}
          </Button>
        </Focusable>
        {refreshChoices&&<Focusable className="bookside-refresh-options" flow-children="vertical">
          <Button aria-label="Scan device" onClick={scan} disabled={busy}>
            <FaHdd size={18} aria-hidden/><span>Scan device<small>Find local files, even offline</small></span>
          </Button>
          <Button aria-label="Refresh Audible" onClick={refreshUS} disabled={busy}>
            <FaCloud size={18} aria-hidden/><span>Refresh Audible<small>Get titles and covers, then scan device</small></span>
          </Button>
        </Focusable>}
      </div>
    {covers&&<div className="bookside-note" role="status">
      {covers.running?<><div>Checking artwork · {covers.done} / {covers.total}</div>
        <ProgressBar nProgress={100*covers.done/covers.total}/></>:
        <div>{covers.done-covers.failed} covers · {(covers.bytes/1048576).toFixed(1)} MiB
          {covers.failed>0?" · "+covers.failed+" unavailable":""}</div>}
    </div>}
    {!!page?.samples&&<PanelSectionRow><ButtonItem layout="below" disabled={busy} onClick={cleanup}>Remove sample books</ButtonItem></PanelSectionRow>}
    <PanelSectionRow><TextField placeholder="Search series, title or author" value={query} bShowClearAction
      onChange={e=>change({query:e.target.value.slice(0,128)})}/></PanelSectionRow>
    <Focusable className="bookside-sorts" flow-children="horizontal">
      {sortOptions.map(([value,label])=><Button key={value} className="bookside-sort" disabled={busy}
        style={{...half,fontSize:12}} aria-pressed={sort===value}
        aria-label={value==="continue"?"Most recently listened":"Sort by "+label.toLowerCase()}
        onOKActionDescription={value==="continue"?"Most recently listened":"Sort by "+label.toLowerCase()}
        onClick={()=>chooseSort(value)}>{label}</Button>)}
    </Focusable>
    <PanelSectionRow><ToggleField label="Downloaded only" checked={offline} onChange={value=>change({offline:value})}/></PanelSectionRow>
    {downloading&&<PanelSectionRow><div style={style}>
      <b>{downloading.title}</b>
      <MemoryMonitor compact/>
      <ProgressBar nTransitionSec={3} focusable={false}
        indeterminate={!downloading.duration}
        nProgress={downloading.duration&&staged!==null?Math.min(99,100*staged/Math.max(1,downloading.duration*16000*2)):0}/>
      {staged!==null&&<div>{(staged/2**30).toFixed(1)+" GB"
        +(downloading.duration?" of ~"+(downloading.duration*16000*2/2**30).toFixed(1)+" GB · "+Math.min(99,Math.round(100*staged/(downloading.duration*16000*2)))+"%":"")}</div>}
    </div></PanelSectionRow>}
    <div className="bookside-note" role="status">
      {message|| (busy&&!opening?"Working…":!page?"Loading books…":!page.total?
        query?"No matching books.":offline?"No downloads found.":"Add M4B, M4A or MP3 files to ~/Audiobooks or ~/Music/Libation/Books, then select Refresh.":
        page.total+(page.total===1?" book":" books")+(offline?"":" · "+items.filter(b=>b.offline).length+" downloaded"))}
    </div>
    {sort==="series"&&page?.audible&&items.length>0&&!items.some(b=>b.series)&&!query&&!offline&&
      <PanelSectionRow><div style={style}>{page.audibleCount?"No series metadata. Check for an update in Bookside Audible US, then choose Refresh → Refresh Audible.":"Choose Refresh → Refresh Audible to load series."}</div></PanelSectionRow>}
    {page&&groups.map(section=><div key={section.title}>
      <div className="bookside-heading">{section.title}<i/>{sort==="continue"&&<small>{section.count}</small>}</div>
      {Array.from(section.groups.values()).map(({key,title,books})=>{
        const series=sort==="series";
        const grouped=!!title&&(series||books.length>1);
        const expanded=!grouped||(series?selected===key:!collapsed.includes(key));
        const toggle=()=>series?openSeries(expanded?"":key):
          collapse(old=>expanded?[...old,key]:old.filter(value=>value!==key));
        const author=series&&books.every(b=>b.author===books[0].author)?books[0].author:"";
        return <div key={key}>
          {grouped&&<PanelSectionRow><Button className="bookside-group" aria-expanded={expanded}
              disabled={busy} onClick={toggle} onOKActionDescription={expanded?"Collapse":"Expand"}>
            <span style={{color:accent}}>{expanded?"⌄":"›"}</span>
            <span style={{flex:1,minWidth:0,overflowWrap:"anywhere"}}>{title}{author&&<small style={{display:"block",overflow:"hidden",textOverflow:"ellipsis"}}>{author}</small>}</span>
            <small>{books.length} {books.length===1?"book":"books"}</small>
          </Button></PanelSectionRow>}
          {expanded&&books.map(book=>{
            const current=running&&!!player.session&&book.session===player.session;
            return <BookRow playback={current?player:undefined} key={book.id} book={book} opening={opening?.id===book.id} shelving={!!opening?.shelving} refreshArt={!!covers&&!covers.running}
            byline={series?[book.number?"Book "+book.number:"",book.author].filter(Boolean).join(" · "):grouped?"":book.author}
            disabled={busy} busy={busy} play={current?transport:()=>play(book.id)} remove={()=>selectRemoval(book)}
            download={page.audible?()=>download(book):undefined}/>;})}
        </div>;
      })}
    </div>)}
    {page?.needsAudibleShortcut&&<PanelSectionRow>
      <ButtonItem layout="below" disabled={busy} onClick={createAudibleShortcut}>Create Audible US shortcut</ButtonItem>
    </PanelSectionRow>}
    </Focusable>
  </PanelSection>;
}

function Content(){
  const [data,set]=useState<State>(empty);
  const [offer,setOffer]=useState<Update>(lastOffer);
  const [checking,setChecking]=useState(false);
  async function checkBeta(){
    if(checking||pending)return;
    setChecking(true);
    try{lastOffer=await checkUpdate();}
    catch{lastOffer={message:"Could not check for updates. Try again."};}
    finally{setOffer(lastOffer);setChecking(false);}
  }
  const [browsing,setBrowse]=useState(false);
  const [pending,wait]=useState("");
  const [notice,tell]=useState<{at:string,msg:string}>({at:"",msg:""});
  const [refresh,update]=useState(0);
  const art=useRef("");
  useEffect(()=>{
    let live=true;
    let handle:number|undefined;
    async function poll(){
      try{
        const s=await status(art.current);
        if(!live)return;
        art.current=s.art;
        set(last=>({...s,image:s.art?(s.image??last.image):""}));
      }catch{
        if(live){art.current="";set({...empty,status:"Reload Bookside in Decky"});}
      }
      if(live)handle=window.setTimeout(poll,2500);
    }
    void poll();
    return ()=>{live=false;window.clearTimeout(handle);};
  },[refresh]);
  async function act(key:string,at:string){
    if(pending)return;
    if(key==="hideCheck"){tell({at:"",msg:""});return;}
    if(key==="library"){setBrowse(true);return;}
    wait(key);
    try{
      if(key==="install"){
        if(!running&&!checking)setOffer({...offer,message:await installBeta(offer)});
        return;
      }
      tell({at,msg:await control(key)});
    }catch{tell({at,msg:"Action unavailable. Reload Bookside."});}
    finally{wait("");update(x=>x+1);}
  }
  function message(at:string){
    return notice.at===at&&notice.msg?<div role="status" style={{...style,color:"#ffda9b"}}>{notice.msg}</div>:null;
  }
  function button(key:string,label:string,at="player",disabled=false){
    return action(label,()=>act(key,at),!!pending||disabled,key,
      pending===key?"Working…":key==="check"||key==="hideCheck"?"Performance & settings":label);
  }
  const playing=data.status==="Playing";
  const running=!!data.offline;
  if(browsing)return <Library player={data} refreshPlayer={()=>update(x=>x+1)} running={running} back={()=>setBrowse(false)} started={()=>{tell({at:"",msg:""});setBrowse(false);update(x=>x+1);}}/>;
  const pos=data.position||0, length=data.length||0;
  const speed=data.speed??10;
  const speedBusy=!!pending||!data.active||!!data.syncBusy;
  const left=data.bookLeft??Math.ceil(Math.max(0,length-pos)*10/speed);
  const speedStyle={...transport,height:36,flex:"0 1 46px",color:palette.muted};
  return <>
    <PanelSection title="Native player">
      <style>{homeStyles}</style>
      <div className="bookside-player-stack">
        <div className="bookside-player">
          <div className="bookside-transport" style={{...line,alignItems:"flex-start",justifyContent:"flex-start",gap:12}}>
            {data.image?<img alt="" src={data.image} width={62} height={62} style={{objectFit:"cover",borderRadius:5}}/>:
              <div style={{background:"#403456",color:accent,borderRadius:6,padding:14,display:"flex"}}><FaBookOpen size={25}/></div>}
            <div style={{minWidth:0,flex:1}}>
              <div style={{fontSize:12,fontWeight:600,color:accent,marginBottom:3,overflowWrap:"anywhere"}}>{data.status==="Closed"?"Ready":data.status}</div>
              <b style={{...style,fontSize:15}}>{data.book||(data.status==="Closed"?"Choose a book":title)}</b>
              {data.author&&<div style={{...style,color:palette.muted}}>{data.author}</div>}
            </div>
              {data.offline&&<Button style={{...transport,flex:"0 0 42px",width:42,minWidth:42,height:42,margin:"-6px -6px 0 0"}}
                disabled={!!pending||!!data.syncBusy} aria-label="Sync now" onOKActionDescription="Sync now"
                onClick={()=>act("syncNow","player")}>
                <SyncIcon/>
              </Button>}
          </div>
          {data.chapter&&<div style={{...style,marginTop:10,fontSize:14,fontWeight:500}}>{data.chapter}</div>}
          {data.saved===false&&<div style={{...style,color:"#ffda9b"}}>Progress not saved</div>}
          {length>0&&<>
            <div style={{height:4,background:palette.track,margin:"10px 0 5px",borderRadius:2}}>
              <div style={{height:4,width:Math.min(100,pos/length*100)+"%",background:accent,borderRadius:2}}/>
            </div>
            <div style={{...line,fontSize:12,flexWrap:"wrap",color:palette.muted,fontVariantNumeric:"tabular-nums",rowGap:2}}>
              {data.chapter&&<span>Chapter · {clock(data.chapterLeft??left)} left</span>}
              <span>Book · {clock(left)} left</span>
            </div>
          </>}
          {data.offline&&<Focusable flow-children="horizontal" className="bookside-transport" style={{display:"flex",marginTop:8}}>
            <Button style={transport} disabled={!data.active||!!pending} onOKActionDescription="Rewind 30 seconds"
              aria-label="Rewind 30 seconds" onClick={()=>act("back","player")}>
              <SkipIcon/>
            </Button>
            <Button style={transport} disabled={!data.active||!!pending}
              onOKActionDescription={playing?"Pause":"Play"} aria-label={playing?"Pause":"Play"}
              onClick={()=>act("toggle","player")}>
              {playing?<FaPause size={26}/>:<FaPlay size={26}/>}
            </Button>
            <Button style={transport} disabled={!data.active||!!pending} onOKActionDescription="Forward 30 seconds"
              aria-label="Forward 30 seconds" onClick={()=>act("forward","player")}>
              <SkipIcon forward/>
            </Button>
          </Focusable>}
          {data.offline&&(data.speedAvailable===false?
            <div style={style}>Speed locked at 1× · scaletempo unavailable</div>:
            <Focusable flow-children="horizontal" className="bookside-transport" style={{display:"flex",justifyContent:"center",alignItems:"center",marginTop:2}}>
              <Button style={speedStyle} disabled={speedBusy||speed<=5} aria-label="Slower" onOKActionDescription="Slower"
                onClick={()=>act("speed "+(speed-1),"player")}><SpeedIcon/></Button>
              <Button style={{...speedStyle,fontSize:14,fontWeight:600,fontVariantNumeric:"tabular-nums",color:accent,flex:"0 1 64px"}} disabled={speedBusy}
                aria-label="Reset speed" onOKActionDescription="Reset speed" onClick={()=>act("speed 10","player")}>
                {(speed/10).toFixed(1)}×
              </Button>
              <Button style={speedStyle} disabled={speedBusy||speed>=20} aria-label="Faster" onOKActionDescription="Faster"
                onClick={()=>act("speed "+(speed+1),"player")}><SpeedIcon plus/></Button>
            </Focusable>)}
          {!data.offline&&<div style={{...style,color:palette.muted,marginTop:8}}>Play local M4B, M4A or MP3 files without signing in.</div>}
          {data.syncNote&&<div style={{...style,fontSize:12,color:palette.muted,textAlign:"center",marginTop:5}} role="status">{data.syncNote}</div>}
        </div>
        {notice.at==="player"&&notice.msg&&<div role="status" style={{...style,color:"#ffda9b"}}>{notice.msg}</div>}
        <Focusable className="bookside-actions" flow-children="horizontal">
          {action("My Library",()=>act("library","player"),!!pending,"primary")}
          {data.offline&&action("Stop offline playback",()=>act("closeOffline","player"),!!pending,"secondary","Stop")}
        </Focusable>
      </div>
    </PanelSection>
    {data.active&&data.mix&&<PanelSection title="Audio mixer"><Mixer mix={data.mix}/></PanelSection>}
    <PanelSection title="Bookside · 1.2.2-beta.3">
      <div className="bookside-tools-stack">
        {action("Check for updates",checkBeta,checking||!!pending,"update",checking?"Checking…":"Check for updates")}
        {!checking&&offer.message&&<div style={style} role="status">
          {offer.message}
          {offer.version&&running&&<div>Stop offline playback to install.</div>}
        </div>}
        {!checking&&offer.version&&offer.hash&&button("install","Install "+offer.version,"update",running)}
        {message("update")}
        {notice.at==="compat"?button("hideCheck","Hide Performance & settings","compat"):
          button("check","Performance & settings","compat")}
        {notice.at==="compat"&&<MemoryMonitor/>}
        {message("compat")}
        {notice.at==="compat"&&<>
          {data.offline&&typeof data.autoBridge==="boolean"&&<>
            <ToggleField label="Auto-start Bluetooth bridge" checked={data.autoBridge}
              disabled={!!pending} onChange={on=>act(on?"enableAutoBridge":"disableAutoBridge","compat")}/>
            <div style={style}>Runs with local books. May route buttons to other players.</div>
          </>}
          {data.offline&&typeof data.playAsToggle==="boolean"&&<>
            <ToggleField label="Play as toggle" checked={data.playAsToggle}
              disabled={!!pending} onChange={on=>act(on?"enablePlayToggle":"disablePlayToggle","compat")}/>
            <div style={style}>For headphones that always send Play. Play from any media app can also pause your book.</div>
          </>}
          {data.offline&&notice.msg.includes("Bluetooth bridge available")&&<>
            <div style={style}>May route buttons to other players. Stops with this book.</div>
            {button("testBridge","Test Bluetooth bridge","compat")}
          </>}
          {notice.msg.includes("Library migration available")&&button("import","Create library migration shortcut","compat")}
          {(notice.msg.includes("AAC decoder · missing")||notice.msg.includes("MP4 reader · missing"))&&button("codecs","Create audio codec shortcut","compat")}
          </>}
      </div>
    </PanelSection>
  </>;
}
export default definePlugin(()=>({name:"Bookside",titleView:<span>Bookside</span>,content:<Content/>,icon:<FaHeadphones/>,onDismount(){}}));
