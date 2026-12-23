// Collector protocol v1. No transport or trusted-author inference lives here.
const valid = (t) => t?.v === 1 && typeof t.version === "string" && Number.isInteger(t.edit_version);
const same = (a, b) => valid(a) && valid(b) && a.version === b.version && a.edit_version === b.edit_version;
// The collector refused before transport only because the CAS version moved (another client, a new hub draft).
// the pressed reply goes once more by itself; any other refusal stays "not sent".
const STALE = /^Inbox changed/;
// The page's own limit for one request (the core takes 20,000 characters). The list of lines on screen (seen) is not
// counted: a long talk must not shorten the reply; 200 lines are under 3,000 characters.
export const tooLong = (q) => JSON.stringify({ ...q, seen: undefined }).length > 1900;
export function boundedRequest(q) {
  if (tooLong(q)) throw Error("Shorten the instruction or reply before sending.");
  return q;
}
export class InboxEditor {
  constructor(message, editor, text = "") {
    this.id = message.id; this.post = message.post; this.at = message.at; this.target = message.target; this.editor = editor;
    this.token = message.inbox; this.text = text; this.instruction = "";
    this.revision = 0; this.control = null; this.request = null; this.proposal = null;
    // delivery: the reply on its way (the head of the queue); waiting: the owner's next replies, in the order pressed.
    this.delivery = null; this.waiting = []; this.error = ""; this.needsHold = false; this.changed = false; this.retry = null;
  }
  edit(text) { this.text = text; this.revision++; }
  rows() { return [this.delivery, ...this.waiting].filter(Boolean); }
  row(rid) { return this.rows().find((x) => x.rid === rid) || null; }
  queued() { return this.rows().filter((x) => x.state === "queued").at(-1) || null; }
  enqueue(row) {
    if (this.delivery && this.delivery.state !== "sent") this.waiting.push(row); else this.delivery = row;
    return row;
  }
  drop(rid) {
    const rows = this.rows().filter((x) => x.rid !== rid);
    this.delivery = rows[0] || null; this.waiting = rows.slice(1);
  }
  direct(text) { this.instruction = text; this.revision++; }
  observe(message) {
    // The same message with new words (the other person edited it): what the owner is writing still answers it.
    if (this.at && message.at === this.at && message.target === this.target && !this.changed) {
      if (message.post === this.post && (!valid(message.inbox) || !valid(this.token) || message.inbox.version === this.token.version)) return;
      this.post = message.post;
      if (valid(message.inbox)) {
        this.token = message.inbox; this.control = null; this.request = null; this.proposal = null;
        this.needsHold = !(message.inbox.held && message.inbox.holder === this.editor);
      }
      return;
    }
    if (message.post !== this.post || valid(message.inbox) && valid(this.token) && message.inbox.version !== this.token.version) {
      this.changed = true;
      this.error = "The conversation changed. Review the current message before continuing.";
    }
  }
  hold(rid, token = this.token, action = "hold") {
    if (this.changed) throw Error("The conversation changed. Review the current message before continuing.");
    if (this.control || this.queued()) throw Error("Wait for the current request to be confirmed.");
    if (!valid(token)) throw Error("The current conversation is unavailable. Refresh Inbox.");
    if (valid(this.token) && (token.version !== this.token.version || token.edit_version < this.token.edit_version))
      throw Error("The editor changed. Reopen the current conversation.");
    const q = boundedRequest({ kind: "draft_control", id: this.id, rid, inbox: token, editor: this.editor, action });
    this.control = { rid, token, action }; this.error = "";
    return q;
  }
  // Another client of the same owner holds the conversation (or several legacy holders do): explicit takeover only.
  canTakeover(token = this.token) {
    return !this.changed && !this.control && !this.queued() && valid(token) && token.held === true && token.holder !== this.editor;
  }
  takeover(rid, token = this.token) {
    if (!this.canTakeover(token)) throw Error("This conversation is not held by another client.");
    return this.hold(rid, token, "takeover");
  }
  ready() {
    if (this.changed) throw Error("The conversation changed. Review the current message before continuing.");
    if (this.error) throw Error(this.error);
    if (this.control || this.retry) throw Error("Wait for the current request to be confirmed.");
    if (this.needsHold || !valid(this.token) || !this.token.held || this.token.holder !== this.editor)
      throw Error("Confirm this editor before continuing.");
  }
  // The owner's reply waits for nothing it does not need: behind a reply on its way it queues, and this editor's own
  // hold may still be unconfirmed (the collector reads the hold first, then the reply). Another client's hold stops it.
  canSend() {
    if (this.changed) throw Error("The conversation changed. Review the current message before continuing.");
    if (this.retry || this.control && (this.control.revision || this.control.action !== "hold"))
      throw Error("Wait for the current request to be confirmed.");
    if (this.queued()) return;
    if (!this.control) return this.ready();
    if (this.error) throw Error(this.error);
  }
  revise(rid) {
    if (this.queued()) throw Error("Your reply is still being sent. Try again once it is out.");
    this.ready();
    if (!this.instruction.trim()) throw Error("Enter your private draft instruction.");
    const q = boundedRequest({ kind: "ask", what: "draft", id: this.id, post: this.post, rid, inbox: this.token,
      editor: this.editor, instruction: this.instruction, draft: this.text });
    this.proposal = null;
    this.request = { rid, revision: this.revision, token: this.token };
    this.control = { rid, token: this.token, action: "hold", revision: true };
    return q;
  }
  // files: uploaded paths of the reply; they travel with the send and with its one automatic resend.
  // seen: the lines after the answered message on screen at the press (docs/inbox-management.md); the resend keeps it.
  send(rid, text, {at, target, files, seen} = {}) {
    this.canSend();
    if (!text.trim()) throw Error("Write your reply first.");
    const token = this.queued()?.token || this.token;
    const q = boundedRequest({ kind: "send", id: this.id, rid, inbox: token, editor: this.editor, text, ...(at ? {at} : {}), ...(target ? {target} : {}), ...(seen ? {seen} : {}), ...(files?.length ? {files} : {}) });
    this.enqueue({ rid, token, text, target, at, files, seen, state: "queued", revision: this.revision });
    return q;
  }
  // The one automatic resend after a CAS-only refusal: same text and target, new rid, current token, replaces.
  resend(rid) {
    const r = this.retry;
    if (!r) throw Error("Nothing to resend.");
    this.retry = null;
    try { this.canSend(); } catch (e) { this.retry = r; throw e; }
    const q = boundedRequest({ kind: "send", id: this.id, rid, inbox: this.token, editor: this.editor, text: r.text,
      replaces: r.replaces, ...(r.target ? {target: r.target} : {}), ...(r.seen ? {seen: r.seen} : {}), ...(r.files?.length ? {files: r.files} : {}) });
    this.enqueue({ rid, token: this.token, text: r.text, target: r.target, files: r.files, seen: r.seen, state: "queued", resend: true, revision: this.revision });
    return q;
  }
  giveUp(error) {
    this.retry = null; this.needsHold = true;
    this.error = error || "The reply was not sent.";
  }
  // Called only for collector-authored facts by the feed adapter.
  receive(d) {
    if (d.id && d.id !== this.id) return false;
    if (d.kind === "draft_state" && this.control?.rid === d.rid) {
      const c = this.control, t = d.inbox;
      if (this.changed || !valid(t) || t.version !== c.token.version || t.edit_version <= c.token.edit_version
          || valid(this.token) && (t.version !== this.token.version || t.edit_version <= this.token.edit_version)
          || t.held !== (c.action !== "release") || (t.held && t.holder !== this.editor)) {
        this.error = "The editor confirmation does not match this conversation."; return false;
      }
      this.token = t; this.control = null; this.error = ""; this.needsHold = false; return true;
    }
    // The hold went away without this client asking (docs/inbox-management.md, "Hold term" and "Takeover"): its term ended
    // ("expired:<edit_version>:<id>") or another client took it over. The local text stays; a hold must be taken again
    // before the next send, so the field stops believing it holds and the next edit asks for a fresh hold.
    if (d.kind === "draft_state" && valid(d.inbox) && valid(this.token) && !this.changed && !this.control
        && d.inbox.version === this.token.version && d.inbox.edit_version > this.token.edit_version
        && (d.reason === "expired" && typeof d.rid === "string" && d.rid.startsWith("expired:")
            || this.token.held === true && this.token.holder === this.editor && d.inbox.holder !== this.editor)) {
      this.token = d.inbox; this.needsHold = true; return true;
    }
    if (["draft_control_failed", "ask_failed", "revision_rejected"].includes(d.kind)
        && (this.control?.rid === d.rid || this.request?.rid === d.rid)) {
      this.control = null;
      // A hold that lost to the owner's own reply on its way is no refusal: the reply itself tells how it ended.
      if (this.queued()) this.needsHold = true; else this.error = d.error || "The current request was refused.";
      return true;
    }
    if (d.kind === "draft_proposal" && this.request?.rid === d.rid && d.post === this.post
        && d.editor === this.editor && d.requires_apply === true && same(d.inbox, this.token)
        && [d.text, d.context, d.next_action].every((x) => typeof x === "string")) {
      this.proposal = { ...d, revision: this.request.revision }; return true;
    }
    const row = this.row(d.rid);
    if (!row || row.state === "sent" || row.target && d.target !== row.target) return false;
    const duplicate = d.kind === "send_duplicate" && d.version === row.token.version && d.state === "sent" && d.receipt?.id;
    if (duplicate || d.kind === "sent" && same(d.submitted_inbox, row.token) && d.receipt?.id) {
      const last = this.rows().length === 1;
      if (!last) this.drop(d.rid); else row.state = "sent";
      if (!duplicate) this.token = d.inbox;
      // What the owner typed after pressing Send is the next reply, not this one.
      if (last && row.revision === this.revision) this.text = "";
      this.error = ""; return true;
    }
    if (["send_blocked", "send_failed"].includes(d.kind) && !d.unresolved) {
      const head = row === this.delivery;
      this.drop(d.rid); this.needsHold = true;
      if (d.kind === "send_blocked" && STALE.test(d.error || "") && row.state === "queued" && !row.resend && !row.at && !this.queued()
          && !this.changed && valid(d.inbox) && (!valid(this.token) || d.inbox.edit_version >= this.token.edit_version)) {
        this.token = d.inbox; this.needsHold = !(d.inbox.held && d.inbox.holder === this.editor);
        this.retry = { replaces: d.rid, text: row.text, target: row.target, ...(row.seen ? {seen: row.seen} : {}), ...(row.files?.length ? {files: row.files} : {}) }; this.error = ""; return true;
      }
      if (head && !this.queued()) this.error = d.error || "The reply was not sent.";
      return true;
    }
    // Not known to be out: this reply is not repeated, and the owner may still write the next one.
    if (["send_uncertain", "send_duplicate", "scheduled"].includes(d.kind) || d.kind === "send_failed" && d.unresolved) {
      row.state = d.kind === "scheduled" ? "scheduled" : "unresolved"; return true;
    }
    return false;
  }
  // Apply is the owner's gesture: a newer edit or token never asks for another one.
  apply() {
    if (!this.proposal) throw Error("No draft to apply.");
    this.text = this.proposal.text; this.revision++;
    const applied = this.proposal; this.proposal = null; return applied;
  }
}
