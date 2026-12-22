// The owner's replies to one person queue behind each other: order, reload, lost answer, refusal, double press.
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';

const source=readFileSync(process.argv[2],'utf8').replace(/^import .*;\s*$/gm,'').replace(/^export default /gm,'').replace(/^export /gm,'');
const load=async file=>await import('data:text/javascript,'+encodeURIComponent(readFileSync(`web/${file}.js`,'utf8')));
const dependencies={};
for (const file of ['working-hours','provider-read','read-state','conversation-pins','conversation-chain','open-target','list-advance','editor-state']) Object.assign(dependencies,await load(file));
const names=(await load('provider-read'));
const alias={providerReadState:names.providerReadState,localReadState:(await load('read-state')).localReadState,conversationPins:(await load('conversation-pins')).conversationPins};
const values=new Map();
const storage={getItem:k=>values.get(k)??null,removeItem:k=>values.delete(k),setItem:(k,v)=>values.set(k,v)};
const page=()=>{
  const ctx=vm.createContext({T:(ru,en)=>en,console,URL,Map,Set,setTimeout,clearTimeout,crypto,localStorage:storage,...dependencies,...alias});
  vm.runInContext(source+'\nglobalThis.test={sendReply,savedDraft,saveDraft,sends,msgs,pendingReply,pendingRows:typeof pendingRows==="undefined" ? undefined : pendingRows,settlePendingReply,restorePendingReply,returnRefused:typeof returnRefused==="undefined" ? undefined : returnRefused,isArchived,done,inFolder,canReply,replyArchived,answered,composing,repeatedReply:typeof repeatedReply==="undefined" ? undefined : repeatedReply,replyStateText:typeof replyStateText==="undefined" ? undefined : replyStateText,replyLate,retryFailedReply,setHub:h=>hub=h,error:()=>error};',ctx);
  return ctx.test;
};
const hub=post=>({snapshot:()=>({sessions:[]}),postFeed:post});
const m={id:'one',src:'telegram',contact:'contact',reply:true,target:'target',at:'2026-01-01T10:00:00Z'};
const old=(t,s=5)=>{   // everything on its way was pressed s seconds earlier
  for(const x of t.sends.values())x.ts-=s;
  for(const [key,value] of values){const row=JSON.parse(value);if(row.q){for(const x of [row,...(row.next || [])])x.ts-=s;values.set(key,JSON.stringify(row));}}
};

// Three in a row while the first is still on its way; the network keeps the order pressed.
let requests=[],release;
let t=page();t.msgs.set(m.id,m);
t.setHub(hub(text=>{const q=JSON.parse(text);requests.push(q);return requests.length===1 ? new Promise(r=>release=()=>r({})) : Promise.resolve({});}));
const first=t.sendReply(m,'First');
await new Promise(r=>setTimeout(r));
const second=t.sendReply(m,'Second'),third=t.sendReply(m,'Third');
await new Promise(r=>setTimeout(r));
assert.deepEqual(requests.map(q=>q.text),['First'],'The next request waits for the answer about the previous one');
assert.equal(t.sends.size,3,'All three are visible at once');
release();await Promise.all([first,second,third]);
assert.deepEqual(requests.map(q=>q.text),['First','Second','Third']);
assert.deepEqual(requests.map(q=>q.after),[undefined,requests[0].rid,requests[1].rid]);
assert.equal(t.error(),'');
const states=()=>requests.map(q=>t.replyStateText(t.sends.get(q.rid)));
assert.notEqual(states()[0],states()[1],'A queued reply says so');
assert.equal(states()[1],states()[2]);
old(t,1000);
assert.equal(t.replyLate(t.sends.get(requests[0].rid)),true);
assert.equal(t.replyLate(t.sends.get(requests[1].rid)),false,'A reply behind another one is not late');

// Reload with the queue: every reply is still there, none is posted again.
const count=requests.length;
t=page();t.msgs.set(m.id,m);t.setHub(hub(async text=>{requests.push(JSON.parse(text));return {};}));
t.restorePendingReply(m);
assert.deepEqual([...t.sends.values()].map(x=>x.text),['First','Second','Third']);
assert.equal(requests.length,count);
await t.sendReply(m,'Third');
assert.equal(requests.length,count,'The same press after a reload is not a second reply');

// The first is delivered, the second is refused: the third stays, the refusal is visible, the conversation is open.
const [a,b,c]=requests.map(q=>q.rid);
t.sends.set(a,{...t.sends.get(a),state:'ok'});await t.settlePendingReply(m,a);
assert.deepEqual([...t.pendingRows(m)].map(x=>x.q.rid),[b,c]);
t.sends.set(b,{...t.sends.get(b),state:'fail'});await t.settlePendingReply(m,b);
t.sends.set(c,{...t.sends.get(c),state:'fail'});await t.settlePendingReply(m,c);
assert.equal(values.has([...values.keys()].find(k=>k.includes('pending')) || ''),false);
t.replyArchived.add(m.id);t.answered.add(m.id);
assert.equal(t.isArchived(m),false);assert.equal(t.done(m),false);
assert.equal(t.inFolder(m,'failed'),true);assert.equal(t.canReply(m),true);

// Refused words return to the empty field, never over what the owner is typing.
const field=text=>{const st={text,files:[],box:{set(v){st.shown=v.text;}}};t.composing.set(m.id,st);return st;};
let st=field('');t.returnRefused(m,c);assert.equal(st.shown,'Third');
st=field('Typing now');t.returnRefused(m,c);assert.equal(st.shown,undefined);assert.equal(st.text,'Typing now');
t.composing.clear();

// Lost answer to the post: unknown, not repeated, and the next one still queues behind it.
values.clear();requests=[];
t=page();t.msgs.set(m.id,m);t.setHub(hub(async text=>{requests.push(JSON.parse(text));throw Error('offline');}));
await t.sendReply(m,'Uncertain');
assert.equal(t.sends.get(requests[0].rid).state,'unresolved');assert.equal(t.error(),'');
await t.sendReply(m,'Uncertain');assert.equal(requests.length,1,'A double press after a lost answer is not repeated');
await t.sendReply(m,'Next');assert.equal(requests[1].after,requests[0].rid);
old(t,60);
await t.sendReply(m,'Much later');assert.equal(requests[2].after,undefined,'Nothing waits for a request that never arrived');
console.log('Owner replies queue in order and survive reload, refusal and a lost answer without duplicates.');
