import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const source=readFileSync(new URL('../web/editor-state.js',import.meta.url),'utf8');
const {InboxEditor}=await import('data:text/javascript,'+encodeURIComponent(source));
const token={v:1,version:'source-A',edit_version:0,held:false,holder:null};
const message={id:'source',post:'p42',inbox:token};
const start=()=>new InboxEditor(message,'web-tab','Owner exact draft');
const confirm=(e,rid='hold')=>{
  e.hold(rid);
  const held={...token,edit_version:1,held:true,holder:'web-tab'};
  assert.equal(e.receive({kind:'draft_state',id:'source',rid,inbox:held}),true);return held;
};
for (const kind of ['thread','media','msg','status']) {
  const idle=start();
  assert.equal(idle.receive({kind,id:'source'}),false);
  assert.equal(idle.text,'Owner exact draft');
}
const e=start();assert.throws(()=>e.send('send','Hello'),/Confirm/);
const hold=e.hold('hold');assert.equal(hold.editor,'web-tab');
assert.equal(e.receive({kind:'draft_state',id:'other',rid:'hold',inbox:{...token,edit_version:1}}),false);
{ // The owner's reply does not wait for this editor's own hold; a revision and a takeover still hold it back.
  const early=start();early.hold('early-hold');
  assert.equal(early.send('early','Hello').inbox.edit_version,0);
  assert.equal(early.receive({kind:'draft_control_failed',id:'source',rid:'early-hold',error:'Unresolved delivery'}),true);
  assert.equal(early.error,'');assert.equal(early.delivery.state,'queued');
  const revising=start();confirm(revising);revising.direct('Shorter.');revising.revise('ask-first');
  assert.throws(()=>revising.send('send','Hello'),/Wait/);
  const taking=start();taking.observe({...message,inbox:{...token,edit_version:1,held:true,holder:'other'}});
  taking.token={...token,edit_version:1,held:true,holder:'other'};taking.takeover('take');
  assert.throws(()=>taking.send('send','Hello'),/Wait/);
}
e.receive({kind:'draft_control_failed',id:'source',rid:'hold',error:'Other client is editing'});
assert.equal(e.text,'Owner exact draft');assert.throws(()=>e.send('send','Hello'),/Other client/);
const revised=start();const held=confirm(revised);revised.edit('');revised.direct('Suggest 11 instead.');
const q=revised.revise('ask');assert.equal(q.draft,'');assert.equal(q.post,'p42');
const current={...held,edit_version:2};revised.receive({kind:'draft_state',id:'source',rid:'ask',inbox:current});
const proposal={kind:'draft_proposal',id:'source',post:'p42',rid:'ask',editor:'web-tab',inbox:current,
  text:'Could we meet at 11?',context:'The time changed.',next_action:'Review the reply.',requires_apply:true};
assert.equal(revised.receive({...proposal,post:'p41'}),false);
assert.equal(revised.receive({...proposal,editor:'other-client'}),false);
assert.equal(revised.receive(proposal),true);assert.equal(revised.text,'');
revised.edit('My newer edit');assert.equal(revised.apply().text,'Could we meet at 11?');assert.equal(revised.text,'Could we meet at 11?');
const accepted=start();confirm(accepted);accepted.direct('Suggest 11.');accepted.revise('ask');
accepted.receive({kind:'draft_state',id:'source',rid:'ask',inbox:current});accepted.receive(proposal);
assert.equal(accepted.apply().text,'Could we meet at 11?');
const send=accepted.send('send','Only the approved reply');assert.equal(send.text,'Only the approved reply');
assert.equal('instruction' in send,false);assert.deepEqual(accepted.send('send2','Again').inbox,send.inbox);
assert.deepEqual(accepted.rows().map(x=>x.rid),['send','send2']);
assert.throws(()=>accepted.revise('too-early'),/still being sent/);
assert.equal(accepted.receive({kind:'sent',id:'source',rid:'send',submitted_inbox:current,inbox:current}),false);
assert.equal(accepted.receive({kind:'send_uncertain',id:'source',rid:'send',error:'Unresolved'}),true);
assert.equal(accepted.delivery.state,'unresolved');assert.equal(accepted.error,'');
assert.equal(accepted.row('send2').state,'queued');
assert.equal(accepted.text,'Could we meet at 11?');
const uncertain=start();confirm(uncertain);uncertain.send('unknown','Exact reply');
assert.equal(uncertain.receive({kind:'send_failed',id:'source',rid:'unknown',unresolved:true,error:'Unknown delivery'}),true);
assert.equal(uncertain.delivery?.state,'unresolved');
assert.equal(uncertain.error,'');
assert.equal(uncertain.send('next','Next reply').rid,'next');assert.equal(uncertain.delivery.rid,'unknown');
{ // A queue of three: each keeps the token it was pressed with, facts are matched by rid, typed text survives.
  const q=start(),v=confirm(q);q.edit('One');q.send('q1','One');q.edit('Two');q.send('q2','Two');q.send('q3','Three');
  q.edit('Typed meanwhile');const fact=(rid)=>({kind:'sent',id:'source',rid,submitted_inbox:v,inbox:{...v,held:false},receipt:{id:rid}});
  assert.equal(q.receive(fact('q1')),true);assert.deepEqual(q.rows().map(x=>x.rid),['q2','q3']);
  assert.equal(q.receive({kind:'send_failed',id:'source',rid:'q3',error:'Refused'}),true);
  assert.equal(q.error,'');assert.deepEqual(q.rows().map(x=>x.rid),['q2']);
  assert.equal(q.receive(fact('q2')),true);assert.equal(q.delivery.state,'sent');
  assert.equal(q.receive(fact('q2')),false);assert.equal(q.text,'Typed meanwhile');
}
{ // The other person edited the message being answered: same place and time, new words, the reply goes on.
  const at={...message,at:'2099-01-01T10:00:00Z',target:'t'},e=new InboxEditor(at,'web-tab','Reply');
  e.observe({...at,post:'p43',inbox:{...token,version:'edited'}});
  assert.equal(e.changed,false);e.hold('again');assert.equal(e.send('s','Reply').inbox.version,'edited');
  e.observe({...at,at:'2099-01-01T10:05:00Z',post:'p44',inbox:{...token,version:'newer'}});assert.equal(e.changed,true);
}
const done=start();const version=confirm(done);done.send('send','Owner reply');
assert.equal(done.receive({kind:'sent',id:'source',rid:'send',submitted_inbox:{...version,version:'other'},receipt:{id:'id'}}),false);
assert.equal(done.receive({kind:'sent',id:'source',rid:'send',submitted_inbox:version,inbox:{...version,held:false},receipt:{id:'real-id'}}),true);
assert.equal(done.delivery.state,'sent');
done.edit('A newer owner draft');
for (const kind of ['send_failed','send_blocked','send_uncertain','scheduled','canceled','send_duplicate']) {
  assert.equal(done.receive({kind,id:'source',rid:'send',state:'pending',error:'Late obsolete delivery update'}),false);
  assert.equal(done.delivery?.state,'sent');
  assert.equal(done.error,'');
  assert.equal(done.text,'A newer owner draft');
}
for (const kind of ['sent','send_duplicate']) {
  assert.equal(done.receive({kind,id:'source',rid:'send',submitted_inbox:version,inbox:version,version:version.version,state:'sent',receipt:{id:'real-id'}}),false);
  assert.equal(done.text,'A newer owner draft');
}
const changed=start();confirm(changed);changed.observe({...message,inbox:{...token,version:'new-facts'}});
assert.throws(()=>changed.send('send','Old reply'),/conversation changed/);
const scheduled=start();confirm(scheduled);
assert.equal(scheduled.send('scheduled','Exact future reply',{at:'2099-06-17T15:30:00.000Z'}).at,'2099-06-17T15:30:00.000Z');
const bound=start();const boundVersion=confirm(bound);
assert.equal(bound.send('bound','Exact recipient',{target:'recipient-a'}).target,'recipient-a');
for(const target of [undefined,'recipient-b']) {
  assert.equal(bound.receive({kind:'send_failed',id:'source',rid:'bound',target,error:'Wrong target'}),false);
  assert.equal(bound.receive({kind:'sent',id:'source',rid:'bound',target,submitted_inbox:boundVersion,inbox:boundVersion,receipt:{id:'wrong'}}),false);
}
assert.equal(bound.delivery.state,'queued');
assert.equal(bound.receive({kind:'sent',id:'source',rid:'bound',target:'recipient-a',submitted_inbox:boundVersion,inbox:boundVersion,receipt:{id:'right'}}),true);
for (const kind of ['sent','send_duplicate']) {
  const recovered=start(),v=confirm(recovered);recovered.send('recover','Exact reply');
  recovered.receive({kind:'send_uncertain',id:'source',rid:'recover'});
  assert.equal(recovered.error,'');assert.equal(recovered.delivery.state,'unresolved');
  assert.equal(recovered.receive({kind,id:'source',rid:'recover',submitted_inbox:v,inbox:v,version:v.version,state:'sent',receipt:{id:'confirmed'}}),true);
  assert.equal(recovered.error,'');
}
for (const kind of ['send_failed','send_blocked']) {
  const retry=start(),first=confirm(retry);retry.send('first','Original reply',{target:'recipient-a'});
  assert.equal(retry.receive({kind,id:'source',rid:'first',target:'recipient-a',error:'Definitive refusal'}),true);
  retry.edit('Newer owner edit');assert.throws(()=>retry.send('retry','Newer owner edit'),/refusal/);
  retry.hold('reconfirm');assert.equal(retry.error,'');
  assert.equal(retry.receive({kind:'draft_state',id:'source',rid:'reconfirm',inbox:first}),false);
  assert.throws(()=>retry.send('retry','Newer owner edit'),/confirmation/);
  const next={...first,edit_version:2};
  assert.equal(retry.receive({kind:'draft_state',id:'source',rid:'reconfirm',inbox:next}),true);
  assert.equal(retry.send('retry',retry.text,{target:'recipient-a'}).text,'Newer owner edit');
  assert.equal(retry.receive({kind,id:'source',rid:'first',target:'recipient-a'}),false);
  assert.equal(retry.delivery.rid,'retry');
}
console.log('Inbox editor: identity, CAS, stale proposals, Apply without a second gesture and truthful delivery passed');
const refusedChanged=start();confirm(refusedChanged);refusedChanged.send('refused','Original');
refusedChanged.receive({kind:'send_blocked',id:'source',rid:'refused',error:'Definitive refusal'});
refusedChanged.observe({...message,inbox:{...token,version:'replacement'}});
assert.throws(()=>refusedChanged.hold('fresh',{...token,version:'replacement'}),/conversation changed/);
const monotonic=start();confirm(monotonic);monotonic.token={...monotonic.token,edit_version:5};
assert.throws(()=>monotonic.hold('old',{...monotonic.token,edit_version:1}),/changed|current/);
// Takeover: the owner continues on this client a conversation another client holds.
{
  const other={...token,edit_version:3,held:true,holder:'phone-1'};
  const t=new InboxEditor({...message,inbox:other},'web-tab','Web draft');
  assert.equal(start().canTakeover(),false);                       // free conversation: plain hold
  assert.equal(t.canTakeover(),true);
  t.hold('plain');t.receive({kind:'draft_control_failed',id:'source',rid:'plain',error:'Another client holds this editor; retain local text'});
  assert.throws(()=>t.send('s0','Web draft'),/Another client/);assert.equal(t.canTakeover(),true);
  const q=t.takeover('take');
  assert.deepEqual([q.kind,q.action,q.editor,q.inbox,q.id],['draft_control','takeover','web-tab',other,'source']);
  assert.equal(t.canTakeover(),false);                              // one request at a time
  assert.equal(t.receive({kind:'draft_state',id:'source',rid:'take',inbox:{...other,edit_version:4,holder:'phone-1'}}),false); // not ours: refused
  const again=new InboxEditor({...message,inbox:other},'web-tab','Web draft');again.takeover('take');
  const mine={...other,edit_version:4,holder:'web-tab'};
  assert.equal(again.receive({kind:'draft_state',id:'source',rid:'take',inbox:mine}),true);
  assert.equal(again.canTakeover(),false);assert.equal(again.text,'Web draft');
  assert.equal(again.send('send','Web draft').inbox,mine);
  const newer={...other,edit_version:5};                            // the feed already shows a later token of the holder
  const late=new InboxEditor({...message,inbox:other},'web-tab','Web draft');
  assert.equal(late.canTakeover(newer),true);assert.equal(late.takeover('take2',newer).inbox,newer);
  late.receive({kind:'draft_control_failed',id:'source',rid:'take2',error:'Inbox changed; refresh the current item before acting'});
  assert.equal(late.text,'Web draft');assert.equal(late.canTakeover(newer),true);
  const main=readFileSync(new URL('../web/main.js',import.meta.url),'utf8');
  assert.match(main,/inboxProtocol\?\.takeover\s*===\s*true/);     // offered only when the collector announces it
  assert.match(main,/confirmEditor\(m,\s*st,\s*"takeover"\)/);
}
