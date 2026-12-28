export type Book={session?:string,id:string,title:string,author:string,offline:boolean,resume:number,duration:number|null,
  recent?:number,series?:string,number?:string,surname?:string,finished?:boolean};
export const sortOptions=[["continue","Recent"],["title","Title"],["author","Author"],["series","Series"]] as const;
export type LibrarySort=typeof sortOptions[number][0];

function monthsAgo(today:Date,n:number){
  const start=new Date(today.getFullYear(),today.getMonth()-n,1);
  const last=new Date(start.getFullYear(),start.getMonth()+1,0).getDate();
  start.setDate(Math.min(today.getDate(),last));
  return +start;
}
export function listeningPeriod(stamp:number|undefined,now:Date){
  if(!stamp)return "No listening history";
  const time=stamp*1000;
  const y=now.getFullYear(),m=now.getMonth(),d=now.getDate();
  if(time>=+new Date(y,m,d))return "Today";
  if(time>=+new Date(y,m,d-(now.getDay()+6)%7))return "This week";
  if(time>=+new Date(y,m,1))return "This month";
  if(time>=monthsAgo(now,3))return "Last 3 months";
  if(time>=monthsAgo(now,6))return "Last 6 months";
  if(time>=+new Date(y,0,1))return "This year";
  return "Older";
}
const fold=(s:string)=>s.normalize("NFKD").replace(/\p{M}/gu,"").toLowerCase();
function letter(s:string){
  const c=Array.from(fold(s))[0];
  return c&&/\p{L}/u.test(c)?c.toUpperCase():"#";
}
type Group={key:string,title:string,books:Book[]};
type Section={title:string,count:number,groups:Map<string,Group>};
export function sections(books:Book[],sort:LibrarySort,now=new Date()){
  const result=new Map<string,Section>();
  for(const b of books){
    const series=b.series||"";
    const heading=sort==="continue"?listeningPeriod(b.recent,now):
      sort==="title"?letter(b.title):
      sort==="author"?b.author?letter(b.surname||b.author):"Unknown author":
      series?letter(series.replace(/^(the|an|a) /i,"")):"No series";
    const section=result.get(heading)??{title:heading,count:0,groups:new Map<string,Group>()};
    section.count++;
    result.set(heading,section);
    const name=sort==="series"?series:sort==="author"?b.author:"";
    const key=fold(name);
    const group:Group=section.groups.get(key)??{key,title:name,books:[]};
    group.books.push(b);
    section.groups.set(key,group);
  }
  return Array.from(result.values());
}
