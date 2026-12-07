/**
 * The page: RFQ container, template picker, parameter panel, preview, DFM panel,
 * history panel.
 *
 * Four things must be visible and must not blur into each other:
 *
 *  - the RFQ is commercial data, the intent record is the design (ADR-0024), and
 *    the RFQ panel says out loud which design belongs to this RFQ;
 *  - the parameter panel lists *every* parameter the template declares, each
 *    with its label, meaning, type, legal range and unit, and each one editable;
 *  - a row's input shows the recorded value, with the user's draft beside it, so
 *    a number on screen is never a number the design does not have;
 *  - the history panel shows the log the design actually has — channel, cost in
 *    grams, milestones, and a way back to any earlier position.
 *
 * Everything decided here is formatting and wiring; the decisions themselves are
 * in `parameterPanel.ts` / `historyPanel.ts` / `dfmPresentation.ts` /
 * `previewState.ts` / `rfqView.ts`, which are the only places with tests.
 */

import {
  ApiFailure,
  addMilestone,
  addUnmetRequirement,
  adoptFix,
  applyMapping,
  changeParameters,
  createRecord,
  editCustomer,
  fetchHistory,
  fetchMaterials,
  fetchRfq,
  fetchTemplates,
  fetchUnmetSummary,
  previewMapping,
  recordRefusal,
  redo as redoRecord,
  replayTo,
  setMaterial,
  undo as undoRecord,
  type MaterialTable,
  type Revision,
} from "./api";
import { bomRows } from "./bomView";
import { deliverableState, toggleViolations } from "./deliverableExport";
import {
  activeHighlightMaterials,
  fixSummary,
  geometryCheck,
  selectViolation,
  violationRows,
  type ViolationRow,
} from "./dfmPresentation";
import {
  canRedo,
  canUndo,
  emptyHistory,
  isViewingHistory,
  latestPosition,
  refreshed,
  replayTarget,
  selectedEntry,
  withSelection,
  type HistoryPanel,
} from "./historyPanel";
import {
  canConfirm,
  confirmFailed,
  confirmRequest,
  confirmSummary,
  confirmed,
  confirming,
  dismissed,
  emptyNl,
  fromPreview,
  keep,
  mapping as beginMapping,
  previewed,
  previewFailed,
  recordFailure,
  recorded,
  refusalNote,
  typing,
  type NlPanel,
} from "./nlMapping";
import {
  acknowledgeConflict,
  applied,
  beginEdit,
  cancelEdit,
  conflictNotice,
  emptyPanel,
  opened,
  refused,
  rows,
  sending,
  shouldSend,
  submitEdit,
  type PanelState,
  type Row,
  type Template,
} from "./parameterPanel";
import { materialForm, materialRequest, type DensityRow } from "./materialForm";
import {
  empty,
  failed,
  startLoading,
  succeeded,
  visibleModel,
  type PreviewState,
} from "./previewState";
import { draftFloor, familyChoices, isSwitch } from "./familyPicker";
import {
  dfmSummary,
  geometryAge,
  isInherited,
  keepsModelWhilePending,
  previewStatus,
  recordTierNotice,
  rowHint,
  type GeometryAge,
} from "./recordTierView";
import { fromServer, summarise, type RfqReadModel } from "./rfqView";
import {
  emptySummary,
  fromSummary,
  summaryLine,
  type UnmetSummary,
} from "./unmetSummary";
import { createViewer, type Viewer } from "./viewer";

const root = document.querySelector<HTMLDivElement>("#app");
if (!root) throw new Error("#app missing");

root.innerHTML = `
  <header class="bar">
    <h1>概念模型</h1>
    <p class="sub">RFQ 记客户与材料,意图记录记设计;参数与自然语言改的是同一份意图记录。</p>
  </header>

  <main class="layout">
    <section class="panel rfq" aria-label="RFQ">
      <h2>RFQ</h2>
      <p id="rfq-design" class="hint">正在创建 RFQ…</p>
      <form id="customer-form" class="parameter-form">
        <label class="parameter">
          <span class="parameter-name">客户</span>
          <input name="name" autocomplete="off" placeholder="客户名称" />
          <span class="parameter-hint">必填</span>
        </label>
        <label class="parameter">
          <span class="parameter-name">联系人</span>
          <input name="contact" autocomplete="off" placeholder="可选" />
          <span class="parameter-hint">可选</span>
        </label>
        <label class="parameter">
          <span class="parameter-name">备注</span>
          <input name="note" autocomplete="off" placeholder="可选" />
          <span class="parameter-hint">可选</span>
        </label>
      </form>
      <p id="rfq-error" class="error" role="alert" hidden></p>

      <h3 class="subhead">材料与密度</h3>
      <form id="material-form" class="parameter-form">
        <label class="parameter">
          <span class="parameter-name">材料牌号</span>
          <input name="grade" autocomplete="off" placeholder="例如 PA66-GF30、PP-T20" />
          <span class="parameter-hint">自由填写;内置表能查到的会自动带出密度</span>
        </label>
        <label class="parameter">
          <span class="parameter-name">密度</span>
          <input name="density" autocomplete="off" inputmode="decimal" placeholder="g/cm³" />
          <span class="parameter-hint">内置表查不到时才需要填;不填不会给出重量</span>
        </label>
        <div class="material-actions">
          <button id="material-submit" type="submit" class="action" disabled>应用材料</button>
          <button id="material-pending" type="button" class="action" hidden>
            牌号确认,密度待定
          </button>
        </div>
        <p id="material-notice" class="hint" aria-live="polite"></p>
        <p id="material-error" class="error" role="alert" hidden></p>
      </form>
      <details class="density-table">
        <summary>内置密度表(牌号 → 密度 → 出处)</summary>
        <table class="bom-table">
          <thead>
            <tr><th>牌号</th><th>密度 (g/cm³)</th><th>出处</th></tr>
          </thead>
          <tbody id="density-rows"></tbody>
        </table>
      </details>

      <h3 class="subhead" id="unmet-title">本次未能满足的需求</h3>
      <ul id="unmet-requirements" class="violations"></ul>
      <form id="unmet-form" class="parameter-form">
        <label class="parameter">
          <span class="parameter-name">这次没做到的</span>
          <input name="text" autocomplete="off" placeholder="例如:这里要加个卡扣" />
          <span class="parameter-hint">记在 RFQ 上,不进意图记录</span>
        </label>
      </form>

      <h3 class="subhead">交付物</h3>
      <div class="deliverable">
        <a id="deliverable-export" class="action" href="#" download>导出交付物(zip)</a>
        <label class="parameter deliverable-switch">
          <span class="parameter-name"
            ><input id="deliverable-include" type="checkbox" checked /> <span
              id="deliverable-switch-label"
            ></span
          ></span>
          <span id="deliverable-note" class="parameter-hint" aria-live="polite"></span>
        </label>
        <p id="deliverable-blocked" class="error" role="alert" hidden></p>
      </div>
    </section>

    <section class="panel templates" aria-label="部件族模板">
      <h2>部件族</h2>
      <div id="templates" class="template-list"></div>
    </section>

    <section class="panel parameters" aria-label="参数">
      <h2>参数</h2>
      <p id="template-name" class="hint"></p>
      <p id="pending-note" class="pending-note" hidden></p>
      <div id="conflict" class="conflict" role="alert" hidden></div>
      <p id="parameter-error" class="error" role="alert" hidden></p>
      <div id="parameter-list" class="parameter-list"></div>
    </section>

    <section class="panel preview" aria-label="3D 预览">
      <div class="preview-head">
        <h2>预览</h2>
        <span id="preview-status" class="status" aria-live="polite"></span>
      </div>
      <div class="canvas-wrap">
        <canvas id="canvas"></canvas>
        <div id="preview-overlay" class="overlay" hidden></div>
      </div>
      <dl id="measurements" class="measurements"></dl>
    </section>

    <section class="panel dfm" aria-label="DFM 检查">
      <h2>DFM 检查</h2>
      <p id="dfm-summary" class="hint" aria-live="polite"></p>
      <p id="dfm-record-tier" class="hint dfm-record-tier" aria-live="polite" hidden></p>
      <p id="dfm-fixes" class="hint dfm-fix-summary" aria-live="polite"></p>
      <p id="dfm-check" class="check-status"></p>
      <ul id="violations" class="violations"></ul>
    </section>

    <section class="panel nl" aria-label="自然语言改动">
      <h2>自然语言改动</h2>
      <p class="hint">
        用一句中文说出想改什么,例如「把壁厚改成 3mm」。系统先把它解释成具体参数改动给你看,确认后才写进意图记录。
      </p>
      <form id="nl-form" class="parameter-form">
        <label class="parameter">
          <span class="parameter-name">这句话</span>
          <input name="sentence" autocomplete="off" placeholder="例如:把长度改成 200mm,宽度改成 80mm" />
          <span class="parameter-hint">可以一句话改多个参数;看不懂的说法会被明确拒绝</span>
        </label>
      </form>
      <p id="nl-status" class="hint" aria-live="polite"></p>
      <div id="nl-proposal" class="nl-proposal" hidden></div>
      <p id="nl-error" class="error" role="alert" hidden></p>
    </section>

    <section class="panel log" aria-label="意图记录">
      <div class="log-head">
        <h2>意图记录</h2>
        <div class="log-actions">
          <button id="undo" type="button" class="action" disabled>撤销</button>
          <button id="redo" type="button" class="action" disabled>重做</button>
          <button id="milestone" type="button" class="action">标记方案分界</button>
          <button id="back-to-latest" type="button" class="action" hidden>回到最新</button>
        </div>
      </div>
      <p id="log-hint" class="hint"></p>
      <ol id="changes" class="changes"></ol>
    </section>

    <section class="panel unmet-report" aria-label="未满足需求汇总">
      <div class="log-head">
        <h2>模板缺口</h2>
        <a id="unmet-export" class="action" href="/api/unmet-requirements?format=csv" download>
          导出 CSV
        </a>
      </div>
      <p id="unmet-summary-line" class="hint" aria-live="polite"></p>
      <div id="unmet-families" class="unmet-families"></div>
    </section>
  </main>
`;

const templatesEl = must<HTMLDivElement>("#templates");
const templateNameEl = must<HTMLParagraphElement>("#template-name");
const pendingNoteEl = must<HTMLParagraphElement>("#pending-note");
const conflictEl = must<HTMLDivElement>("#conflict");
const parameterErrorEl = must<HTMLParagraphElement>("#parameter-error");
const parameterListEl = must<HTMLDivElement>("#parameter-list");
const previewStatusEl = must<HTMLSpanElement>("#preview-status");
const overlayEl = must<HTMLDivElement>("#preview-overlay");
const measurementsEl = must<HTMLDListElement>("#measurements");
const violationsEl = must<HTMLUListElement>("#violations");
const dfmSummaryEl = must<HTMLParagraphElement>("#dfm-summary");
const dfmRecordTierEl = must<HTMLParagraphElement>("#dfm-record-tier");const dfmFixesEl = must<HTMLParagraphElement>("#dfm-fixes");
const dfmCheckEl = must<HTMLParagraphElement>("#dfm-check");
const changesEl = must<HTMLOListElement>("#changes");
const logHintEl = must<HTMLParagraphElement>("#log-hint");
const undoEl = must<HTMLButtonElement>("#undo");
const redoEl = must<HTMLButtonElement>("#redo");
const milestoneEl = must<HTMLButtonElement>("#milestone");
const backToLatestEl = must<HTMLButtonElement>("#back-to-latest");
const canvas = must<HTMLCanvasElement>("#canvas");
const rfqDesignEl = must<HTMLParagraphElement>("#rfq-design");
const customerFormEl = must<HTMLFormElement>("#customer-form");
const rfqErrorEl = must<HTMLParagraphElement>("#rfq-error");
const unmetEl = must<HTMLUListElement>("#unmet-requirements");
const unmetFormEl = must<HTMLFormElement>("#unmet-form");
const unmetTitleEl = must<HTMLHeadingElement>("#unmet-title");
const unmetSummaryLineEl = must<HTMLParagraphElement>("#unmet-summary-line");
const unmetFamiliesEl = must<HTMLDivElement>("#unmet-families");
const unmetExportEl = must<HTMLAnchorElement>("#unmet-export");
const deliverableExportEl = must<HTMLAnchorElement>("#deliverable-export");
const deliverableIncludeEl = must<HTMLInputElement>("#deliverable-include");
const deliverableSwitchLabelEl = must<HTMLSpanElement>("#deliverable-switch-label");
const deliverableNoteEl = must<HTMLSpanElement>("#deliverable-note");
const deliverableBlockedEl = must<HTMLParagraphElement>("#deliverable-blocked");
const nlFormEl = must<HTMLFormElement>("#nl-form");
const nlStatusEl = must<HTMLParagraphElement>("#nl-status");
const nlProposalEl = must<HTMLDivElement>("#nl-proposal");
const nlErrorEl = must<HTMLParagraphElement>("#nl-error");
const materialFormEl = must<HTMLFormElement>("#material-form");
const materialSubmitEl = must<HTMLButtonElement>("#material-submit");
const materialPendingEl = must<HTMLButtonElement>("#material-pending");
const materialNoticeEl = must<HTMLParagraphElement>("#material-notice");
const materialErrorEl = must<HTMLParagraphElement>("#material-error");
const densityRowsEl = must<HTMLTableSectionElement>("#density-rows");

let viewer: Viewer | null = null;
/** The parameter panel: the record's numbers, the user's drafts, its refusals. */
let panel: PanelState = emptyPanel();
let preview: PreviewState = empty();
/** The log as a panel: what exists, where it came from, which position is shown. */
let history: HistoryPanel = emptyHistory();
/**
 * The NL entry point: the sentence, the proposal it produced, and what of that
 * proposal the user still wants (ADR-0019). Kept apart from `panel` because it
 * is not design state — nothing in it exists until the user confirms.
 */
let nl: NlPanel = emptyNl();
/**
 * The record's *latest* revision.
 *
 * Deliberately not overwritten by a replay: while the user is looking at an
 * earlier position, undo/redo and "back to latest" still address the record's
 * head, and a replayed position must never be mistaken for it.
 */
let latest: Revision | null = null;
let rfq: RfqReadModel | null = null;
/** The built-in density table, fetched once; empty until then. */
let materialTable: MaterialTable | null = null;
/**
 * ADR-0021's downgrade switch, in the browser's hands.
 *
 * Defaults to *on* because that is the ADR's decision: the design note is the
 * normal deliverable, and the switch exists only for a customer who refuses it.
 * Held here rather than read off the checkbox so the DOM is a view of the state
 * and every other re-render cannot silently reset the user's choice.
 */
let includeDesignNote = true;
/**
 * What the templates could not express, across every RFQ (ADR-0016).
 *
 * Read on its own rather than folded into the RFQ panel: it is a product-level
 * report (「两个部件族各自缺什么特征」), so it must not change when a different
 * RFQ is open — and a failed read must not take the RFQ panel down with it.
 */
let unmetReport: UnmetSummary = emptySummary();
/**
 * The families the server offered at boot.
 *
 * Cached so the picker can re-render its active state immediately on a switch
 * without a second round trip — and so a failed re-fetch can never empty the
 * picker, which would take away the user's only way to change family.
 */
let families: Template[] = [];
/** Which violation row the user picked; drives the patch lit up in the model. */
let selectedViolation: string | null = null;
/**
 * The tail of the request queue.
 *
 * The engine holds one design and the server builds one revision at a time
 * (ADR-0009), so edits are serialised here rather than fired in parallel: two
 * edits typed in quick succession must both reach the record, in order, or the
 * panel would show a number the record does not contain.
 */
let queue: Promise<void> = Promise.resolve();

function must<T extends Element>(selector: string): T {
  const found = document.querySelector<T>(selector);
  if (!found) throw new Error(`${selector} missing`);
  return found;
}

// -- render ---------------------------------------------------------------

function renderAll(): void {
  renderPreview();
  renderRfq();
  renderParameters();
  renderConflict();
  renderNl();
  renderHistory();
  renderUnmetReport();
}

/**
 * Render the NL panel: the sentence, the proposal, or the refusal.
 *
 * Three things must stay visibly different, because the user's next action
 * depends on which one they are looking at:
 *
 *  - a *proposal* is a thing to confirm — it lists each parameter with the value
 *    it replaces, so a misreading is visible before it is history;
 *  - a *refusal* is not an error, it is an answer: it says the sentence could not
 *    be mapped and lists what this template can change (ADR-0016), so the next
 *    attempt has somewhere to start;
 *  - a *transport/mapper failure* is an error, and says so in red.
 *
 * Nothing here composes a sentence about the design: every string is either the
 * user's own words or copy the server assembled from the schema (ADR-0019).
 */
function renderNl(): void {
  const recordId = latest?.record_id ?? null;
  const sentenceInput = nlFormEl.elements.namedItem("sentence") as HTMLInputElement | null;
  if (sentenceInput && document.activeElement !== sentenceInput) {
    sentenceInput.value = nl.sentence;
  }

  nlErrorEl.hidden = nl.error === null;
  nlErrorEl.textContent = nl.error ?? "";

  nlProposalEl.innerHTML = "";
  nlProposalEl.hidden = nl.status === "idle";
  nlStatusEl.dataset.tone = nl.status === "refused" ? "refused" : "";

  if (recordId === null) {
    nlStatusEl.textContent = "选一个部件族之后才能改参数。";
    nlProposalEl.hidden = true;
    return;
  }

  if (nl.status === "mapping") {
    nlStatusEl.textContent = "正在把这句中文解释成参数改动…";
    return;
  }
  if (nl.status === "idle") {
    nlStatusEl.textContent = "";
    nlProposalEl.hidden = true;
    return;
  }

  const preview = nl.preview;
  if (!preview) {
    nlStatusEl.textContent = "";
    nlProposalEl.hidden = true;
    return;
  }

/**
 * A refusal is an answer, not a fault (ADR-0016).
 *
 * Three things stay visibly distinct: the proposal (a thing to confirm), the
 * refusal (a thing that was kept, with the template's own list of what *can* be
 * changed), and a transport/mapper failure (an error, in red).  Nothing here
 * composes design copy — every string is the user's own words or the server's
 * schema-derived text (ADR-0019).
 */
  if (preview.outcome === "rejected" && preview.rejection) {
    nlStatusEl.textContent = refusalNote(nl) || preview.rejection.message;
    nlProposalEl.append(rejectionBlock(preview.rejection, nl.recordedAsUnmet !== null));
    return;
  }

  const summary = confirmSummary(nl);
  nlStatusEl.textContent =
    nl.status === "confirming"
      ? "正在按确认的改动推导新一版…"
      : "系统把这句中文解释成了下面这些改动;确认后才写入意图记录。";

  const head = document.createElement("p");
  head.className = "nl-head";
  head.textContent = `「${preview.sentence}」→`;
  nlProposalEl.append(head);

  const list = document.createElement("ul");
  list.className = "violations";
  for (const change of preview.changes) {
    list.append(proposalRow(change));
  }
  nlProposalEl.append(list);

  if (summary) {
    const note = document.createElement("p");
    note.className = "hint";
    note.textContent = `${summary.headline}${summary.lines.join(";")}`;
    nlProposalEl.append(note);
  }

  const actions = document.createElement("div");
  actions.className = "nl-actions";

  const confirm = document.createElement("button");
  confirm.type = "button";
  confirm.className = "action";
  confirm.textContent = nl.status === "confirming" ? "写入中…" : "确认并写入";
  confirm.disabled = !canConfirm(nl);
  confirm.addEventListener("click", () => void confirmMapping());

  const cancel = document.createElement("button");
  cancel.type = "button";
  cancel.className = "action";
  cancel.textContent = "取消";
  cancel.disabled = nl.status === "confirming";
  // Cancelling writes nothing, so there is nothing to undo — the record never
  // heard about this proposal.
  cancel.addEventListener("click", () => {
    nl = dismissed(nl);
    renderNl();
  });

  actions.append(confirm, cancel);
  nlProposalEl.append(actions);
}

/**
 * One proposed change, with a tick.
 *
 * The tick is how a user disagrees with *part* of an interpretation — "it got the
 * length right but I said width" — without having to reword the sentence.
 */
function proposalRow(change: { name: string; label: string; text: string }): HTMLElement {
  const item = document.createElement("li");
  item.className = "violation";
  const label = document.createElement("label");
  label.className = "nl-change";

  const tick = document.createElement("input");
  tick.type = "checkbox";
  tick.checked = nl.kept[change.name] === true;
  tick.addEventListener("change", () => {
    nl = keep(nl, change.name, tick.checked);
    renderNl();
  });

  const text = document.createElement("span");
  text.textContent = change.text;
  label.append(tick, text);
  item.append(label);
  return item;
}

/**
 * The refusal block: what happened, and what this template can change instead.
 *
 * The parameter list comes from the schema, not from the model, which is the
 * whole reason a refusal can be trusted as a guide (ADR-0019).  Its heading is
 * the field's own neutral wording, so a refusal never reads as a reprimand.
 */
function rejectionBlock(
  rejection: { detail: string; sentence: string; parameters: { label: string; meaning: string; range: string; current: string }[] },
  kept: boolean,
): HTMLElement {
  const wrap = document.createElement("div");
  wrap.className = "nl-rejection";

  const head = document.createElement("p");
  head.className = "nl-refusal-head";
  head.textContent = `「${rejection.sentence}」没有改动任何参数。`;
  wrap.append(head);

  const field = document.createElement("p");
  field.className = "hint";
  // The neutral wording ADR-0016 requires.  It names the RFQ's shortfall, not
  // the user's mistake — this sentence is delivered to a customer.  And it is
  // only claimed once the server has actually kept it.
  field.textContent = kept
    ? "这句话已作为「本次未能满足的需求」留在 RFQ 上。"
    : "这句话会作为「本次未能满足的需求」留在 RFQ 上。";
  wrap.append(field);

  if (rejection.detail) {
    const detail = document.createElement("p");
    detail.className = "hint";
    detail.textContent = rejection.detail;
    wrap.append(detail);
  }

  const caption = document.createElement("p");
  caption.className = "hint";
  caption.textContent = "这个模板能改的参数:";
  wrap.append(caption);

  const list = document.createElement("ul");
  list.className = "violations";
  for (const parameter of rejection.parameters) {
    const item = document.createElement("li");
    item.className = "violation";
    const name = document.createElement("strong");
    name.textContent = parameter.label;
    const body = document.createElement("span");
    body.textContent = `${parameter.meaning} 范围 ${parameter.range},当前 ${parameter.current}`;
    item.append(name, body);
    list.append(item);
  }
  wrap.append(list);

  const dismiss = document.createElement("button");
  dismiss.type = "button";
  dismiss.className = "action";
  dismiss.textContent = "知道了";
  dismiss.addEventListener("click", () => {
    nl = dismissed(nl);
    renderNl();
  });
  wrap.append(dismiss);

  return wrap;
}

/**
 * Ask the server what one sentence means. Writes nothing.
 *
 * Serialised behind the same queue as edits: the engine holds one design and the
 * server builds one revision at a time, so a preview must not race an edit that
 * is still deriving.
 */
async function requestMapping(): Promise<void> {
  if (!latest) return;
  const sentenceInput = nlFormEl.elements.namedItem("sentence") as HTMLInputElement | null;
  const sentence = (sentenceInput?.value ?? nl.sentence).trim();
  if (!sentence) {
    nl = { ...nl, error: "先说一句想改什么,例如「把壁厚改成 3mm」。" };
    renderNl();
    return;
  }

  nl = beginMapping(typing(nl, sentence));
  renderNl();

  const recordId = latest.record_id;
  const run = queue.then(async () => {
    try {
      nl = previewed(nl, fromPreview(await previewMapping(recordId, sentence)));
    } catch (error) {
      nl = previewFailed(nl, failureMessage(error));
      renderNl();
      return;
    }
    renderNl();
    // Submitting the sentence *is* the act of asking, so a refusal is recorded
    // without a second confirmation (ADR-0016).  It is still a separate call —
    // interpretation writes nothing (ADR-0019) — and the refusal stays on screen
    // either way, so a failed recording costs the user nothing.
    if (nl.status === "refused") {
      try {
        const kept = await recordRefusal(recordId, sentence);
        nl = recorded(nl, { revision: kept.revision, reasonCode: "unmappable" });
        rfq = fromServer(kept);
        // The refusal *is* a line in the record, so the log panel has to show
        // it: it is the evidence that the sentence was kept, and a panel that
        // stayed at the old count would make the promise look empty.
        await refreshHistory(recordId);
        await refreshUnmetReport();
        renderRfq();
        renderHistory();
      } catch (error) {
        nl = recordFailure(nl, failureMessage(error));
      }
      renderNl();
    }
  });
  queue = run.catch(() => undefined);
  await run;
}

/**
 * Confirm the proposal on screen: build it, then append it as one `nl` line.
 *
 * Same build-then-append order as every other write (ADR-0023): a change that
 * never became geometry must not be in the record.  On success the log, the panel
 * and the preview all move together, because they are three views of one design.
 */
async function confirmMapping(): Promise<void> {
  if (!latest) return;
  const recordId = latest.record_id;
  const body = confirmRequest(nl);
  if (!body) return;

  nl = confirming(nl);
  renderNl();

  const run = queue.then(async () => {
    try {
      const updated = await applyMapping(recordId, body);
      nl = confirmed(nl);
      latest = updated;
      panel = applied(panel, updated);
      present(updated);
      await refreshHistory(recordId);
      await refreshRfq(recordId);
      renderAll();
    } catch (error) {
      const failure =
        error instanceof ApiFailure
          ? error.failure
          : { kind: "network", message: failureMessage(error) };
      // The proposal stays on screen: the user may want to drop the change that
      // was refused instead of retyping the whole sentence.
      nl = confirmFailed(nl, failure.message);
      renderNl();
    }
  });
  queue = run.catch(() => undefined);
  await run;
}

/**
 * The one place a failure object becomes the sentence a user reads.
 *
 * `ApiFailure` already carries the server's own copy; anything else (a dropped
 * connection, a parse error) has no message worth showing, so it is described in
 * this side's words — never an empty string, which would look like a silent
 * failure.
 */
function failureMessage(error: unknown): string {
  if (error instanceof ApiFailure) return error.failure.message;
  const message = error instanceof Error ? error.message : "";
  return message || "请求没有完成;检查服务端是否在运行。";
}

function setPreview(next: PreviewState): void {
  preview = next;
  // A new model is a new set of patches, so a pick from the previous model no
  // longer names anything.
  if (next.status !== "ready") selectedViolation = null;
  renderPreview();
}

/**
 * Render the RFQ panel.
 *
 * The one thing this must never blur is which design the RFQ belongs to
 * (ADR-0024): the customer fields are commercial data, the change log is the
 * design, and `designLine` says out loud that they are two documents.
 */
function renderRfq(): void {
  if (!rfq) {
    rfqDesignEl.textContent = "正在创建 RFQ…";
    unmetEl.innerHTML = "";
    materialNoticeEl.textContent = "";
    materialSubmitEl.disabled = true;
    materialPendingEl.hidden = true;
    return;
  }

  const summary = summarise(rfq);
  rfqDesignEl.textContent = `${summary.heading} · ${summary.designLine}`;
  // The heading is the server's wording (ADR-0016), not a second spelling here.
  unmetTitleEl.textContent = summary.unmetRequirementsTitle;

  const nameInput = customerFormEl.elements.namedItem("name") as HTMLInputElement | null;
  const contactInput = customerFormEl.elements.namedItem("contact") as HTMLInputElement | null;
  const noteInput = customerFormEl.elements.namedItem("note") as HTMLInputElement | null;
  if (nameInput) nameInput.value = rfq.customer.name;
  if (contactInput) contactInput.value = rfq.customer.contact;
  if (noteInput) noteInput.value = rfq.customer.note;

  renderMaterial();
  renderDensityTable();
  renderDeliverable();

  unmetEl.innerHTML = "";
  if (summary.unmetRequirements.length === 0) {
    const emptyItem = document.createElement("li");
    emptyItem.className = "violation none";
    emptyItem.textContent = "本次没有记录未满足需求。";
    unmetEl.append(emptyItem);
    return;
  }
  summary.unmetRequirements.forEach((entry) => {
    const item = document.createElement("li");
    item.className = "violation";
    const head = document.createElement("strong");
    head.textContent = entry.text;
    const body = document.createElement("span");
    // The reason is the copy the system gave when it refused; `source` says the
    // sentence came from the NL channel rather than being typed here by hand.
    body.textContent = entry.reason || "未说明原因";
    if (entry.source === "nl") item.dataset.source = "nl";
    item.append(head, body);
    unmetEl.append(item);
  });
}

/**
 * Render the deliverable control (ADR-0021).
 *
 * The switch's position is the user's, so it survives every other re-render; it
 * is read from `includeDesignNote` rather than from the DOM, which keeps the
 * checkbox a *view* of the state instead of a second place it lives. What the
 * server owns — whether an export is possible at all — arrives as `canExport`,
 * and a disabled control says why rather than being silently absent (ADR-0018:
 * no weight, no complete deliverable).
 */
function renderDeliverable(): void {
  if (!rfq) {
    deliverableExportEl.removeAttribute("href");
    deliverableExportEl.setAttribute("aria-disabled", "true");
    deliverableNoteEl.textContent = "";
    deliverableBlockedEl.hidden = true;
    return;
  }

  const state = deliverableState({
    rfqId: rfq.rfqId,
    material: rfq.material,
    includeViolations: includeDesignNote,
  });
  includeDesignNote = state.includeViolations;
  deliverableIncludeEl.checked = includeDesignNote;

  deliverableSwitchLabelEl.textContent = state.switchLabel;
  deliverableNoteEl.textContent = state.note;
  deliverableExportEl.setAttribute("href", state.href);
  deliverableExportEl.setAttribute("download", `${rfq.rfqId}-deliverable.zip`);
  deliverableExportEl.setAttribute("aria-disabled", state.canExport ? "false" : "true");
  deliverableExportEl.classList.toggle("disabled", !state.canExport);
  deliverableBlockedEl.hidden = state.blockedReason === null;
  deliverableBlockedEl.textContent = state.blockedReason ?? "";
}

/** ADR-0021's downgrade switch: on unless the user turns it off. */
function toggleDeliverableNote(): void {
  if (!rfq) return;
  const current = deliverableState({
    rfqId: rfq.rfqId,
    material: rfq.material,
    includeViolations: includeDesignNote,
  });
  includeDesignNote = toggleViolations(current, rfq.rfqId).includeViolations;
  renderDeliverable();
}

async function saveCustomer(): Promise<void> {
  if (!rfq) return;

  const data = new FormData(customerFormEl);
  const fields = {
    name: String(data.get("name") ?? "").trim(),
    contact: String(data.get("contact") ?? "").trim(),
    note: String(data.get("note") ?? "").trim(),
  };

  rfqErrorEl.hidden = true;
  try {
    rfq = fromServer(await editCustomer(rfq.rfqId, fields));
    renderRfq();
  } catch (error) {
    const failure =
      error instanceof ApiFailure
        ? error.failure
        : { kind: "network", message: (error as Error).message };
    rfqErrorEl.hidden = false;
    rfqErrorEl.textContent = failure.message;
    renderRfq();
  }
}

async function addUnmet(): Promise<void> {
  if (!rfq) return;

  const data = new FormData(unmetFormEl);
  const text = String(data.get("text") ?? "").trim();
  if (!text) return;

  rfqErrorEl.hidden = true;
  try {
    rfq = fromServer(await addUnmetRequirement(rfq.rfqId, { text }));
    unmetFormEl.reset();
    renderRfq();
    // The design did not change, so the change log is deliberately not reloaded —
    // but the cross-RFQ report did grow, and it is what the evidence is for.
    await refreshUnmetReport();
  } catch (error) {
    rfqErrorEl.hidden = false;
    rfqErrorEl.textContent = failureMessage(error);
  }
}

/**
 * The material form's own state, recomputed from the two boxes and the table.
 *
 * Nothing is remembered between renders: whether the density box is required is
 * a function of the grade and the table, so re-deriving it on every keystroke is
 * always right, and a stale "needs density" flag can never hide a submit.
 */
function currentMaterialForm() {
  const grade = (materialFormEl.elements.namedItem("grade") as HTMLInputElement | null)?.value ?? "";
  const density =
    (materialFormEl.elements.namedItem("density") as HTMLInputElement | null)?.value ?? "";
  return materialForm(grade, density, (materialTable?.materials ?? []) as DensityRow[]);
}

/**
 * Render the material form: the grade the RFQ holds, and whether a density is owed.
 *
 * The density box is *enabled* only when the table cannot answer — a user should
 * not be able to type a number beside a looked-up grade and have it silently
 * become the figure behind the weight.
 */
function renderMaterial(): void {
  if (!rfq) {
    materialNoticeEl.textContent = "";
    materialSubmitEl.disabled = true;
    return;
  }

  const gradeInput = materialFormEl.elements.namedItem("grade") as HTMLInputElement | null;
  const densityInput = materialFormEl.elements.namedItem("density") as HTMLInputElement | null;
  const holding = rfq.material;

  // Show what the RFQ holds until the user starts typing: the grade they have,
  // and the density they have (or a blank when it is still unknown).
  if (gradeInput && document.activeElement !== gradeInput) {
    gradeInput.value = holding.grade;
  }
  if (densityInput && document.activeElement !== densityInput) {
    densityInput.value =
      holding.densityGCm3 === null ? "" : String(holding.densityGCm3);
  }
  if (densityInput) densityInput.disabled = false;

  const state = currentMaterialForm();
  materialSubmitEl.disabled = !state.canSubmit;
  // A density the table cannot supply, with none typed: the honest next step is
  // "record the grade now, fill the density when the data sheet arrives".
  materialPendingEl.hidden = !(state.needsDensity && state.densityGCm3 === null);

  materialNoticeEl.textContent = state.notice;
  materialErrorEl.hidden = state.error === null;
  materialErrorEl.textContent = state.error ?? "";
}

/** The built-in table, with each row's grade → density → provenance. */
function renderDensityTable(): void {
  if (!materialTable) return;
  densityRowsEl.innerHTML = "";
  for (const row of materialTable.materials) {
    const tr = document.createElement("tr");
    const grade = document.createElement("td");
    grade.textContent = row.grade;
    const density = document.createElement("td");
    density.textContent = String(row.density_g_cm3);
    const source = document.createElement("td");
    source.textContent = row.source;
    tr.append(grade, density, source);
    densityRowsEl.append(tr);
  }
}

/**
 * Apply the material the form currently describes.
 *
 * `pending` is the deliberate "grade confirmed, density not yet" path: it sends
 * an explicit null, and the BOM then reports no weight rather than a guess.
 */
async function saveMaterial(options: { pending?: boolean } = {}): Promise<void> {
  if (!rfq) return;
  const state = currentMaterialForm();
  if (!state.canSubmit && !options.pending) {
    renderMaterial();
    return;
  }

  materialErrorEl.hidden = true;
  materialSubmitEl.disabled = true;
  try {
    const updated = await setMaterial(rfq.rfqId, materialRequest(state, options));
    // The material belongs to the RFQ (ADR-0024), so the *document* is what came
    // back changed; the design's revision did not move and the log did not grow.
    rfq = fromServer(updated.rfq);
    latest = updated;
    panel = adopt(updated);
    present(updated);
    renderMaterial();
    renderRfq();
    renderParameters();
    renderHistory();
  } catch (error) {
    const failure =
      error instanceof ApiFailure
        ? error.failure
        : { kind: "network", message: (error as Error).message };
    materialErrorEl.hidden = false;
    materialErrorEl.textContent = failure.message;
    materialSubmitEl.disabled = false;
  }
}

function renderPreview(): void {
  const url = visibleModel(preview);

  if (preview.status === "loading") {
    previewStatusEl.textContent = "推导中…";
    previewStatusEl.dataset.tone = "loading";
    overlayEl.hidden = false;
    overlayEl.className = "overlay";
    // The wall-thickness check is geometry-tier (ADR-0011): it runs after the
    // rebuild, so its delay *is* the derivation's delay. Saying which check is
    // running is the difference between "slow" and "slow, and here is why".
    overlayEl.textContent = `${geometryCheck(preview).label}…`;
  } else if (preview.status === "failed") {
    previewStatusEl.textContent = "推导失败";
    previewStatusEl.dataset.tone = "error";
    overlayEl.hidden = false;
    overlayEl.className = "overlay error";
    overlayEl.innerHTML = "";
    const title = document.createElement("strong");
    title.textContent = preview.failure.message;
    overlayEl.append(title);
    if (preview.failure.detail) {
      const detail = document.createElement("span");
      detail.textContent = preview.failure.detail;
      overlayEl.append(detail);
    }
  } else if (preview.status === "ready") {
    // A replayed position must not read as "the latest", and a revision whose
    // geometry was carried must not read as "updated" — the same number in the
    // same place would let a user mistake old geometry for a new one.
    const status = previewStatus(
      preview.revision,
      geometryAge(latest ?? { geometry_pending: null }),
      isViewingHistory(history),
    );
    previewStatusEl.textContent = status.text;
    previewStatusEl.dataset.tone = status.tone;
    overlayEl.hidden = true;
  } else {
    previewStatusEl.textContent = "尚未推导";
    previewStatusEl.dataset.tone = "";
    overlayEl.hidden = true;
  }

  renderCheckStatus();

  if (!viewer) return;
  if (url) {
    // Show, then apply the current pick: the highlight lives in the GLB's
    // material names, so it can only be applied once the mesh is loaded.
    void viewer.show(url).then(applyHighlight).catch((error: unknown) => {
      const failure =
        error instanceof ApiFailure
          ? error.failure
          : { kind: "preview_load", message: "预览加载失败" };
      setPreview(failed(preview, failure, preview.status === "ready" ? preview.revision : null));
    });
  } else {
    viewer.clear();
  }
}

/**
 * The geometry-tier check's own line, separate from the preview's status.
 *
 * A violation list with no verdict next to it invites the reading "nothing was
 * found" while the check is still running; this keeps the three states — not
 * run, running, done — visibly distinct.
 */
function renderCheckStatus(): void {
  const status = geometryCheck(preview);
  dfmCheckEl.textContent = status.label;
  dfmCheckEl.dataset.phase = status.phase;
}

function renderParameters(): void {
  const template = panel.template;
  const viewingPast = isViewingHistory(history);
  const floor = draftFloor(template);
  // The draft floor is the family's own number, so it is shown beside the
  // family name rather than in a global legend: a user comparing two families
  // has to be able to see that they are held to different limits.
  const familyFacts = floor === null ? "" : ` · 本族最小拔模 ${floor}°`;
  templateNameEl.textContent = template
    ? viewingPast
      ? `${template.name}${familyFacts} · 正在查看第 ${panel.revision} 条之后的状态(只读)`
      : `${template.name}${familyFacts} · 模板版本 ${template.version}`
    : "";

  const pending = panel.pending;
  pendingNoteEl.hidden = pending === null;
  if (pending !== null) {
    pendingNoteEl.textContent = `第 ${pending} 版正在推导,面板显示的是第 ${panel.revision} 版的实际数值。`;
  }

  parameterListEl.innerHTML = "";
  for (const row of rows(panel)) {
    parameterListEl.append(parameterRow(row));
  }
}

/**
 * One parameter, with everything a semi-professional needs to trust the number:
 * the template's own word for it, what it means, the value the record holds, the
 * legal range, and — when it was not accepted — why.
 */
function parameterRow(row: Row): HTMLElement {  const wrap = document.createElement("div");
  wrap.className = "parameter";

  const head = document.createElement("div");
  head.className = "parameter-head";
  const name = document.createElement("span");
  name.className = "parameter-name";
  name.textContent = row.label;
  const id = document.createElement("span");
  id.className = "parameter-id";
  id.textContent = row.name;
  head.append(name, id);

  const meaning = document.createElement("p");
  meaning.className = "parameter-meaning";
  meaning.textContent = row.meaning;

  const field = document.createElement("div");
  field.className = "parameter-field";

  const inputId = `param-${row.name}`;
  let control: HTMLInputElement | HTMLSelectElement;

  // Editing while looking at a past revision would silently fork the record, so
  // the panel states the rule instead of quietly doing something surprising.
  const viewingPast = isViewingHistory(history);

  if (row.values?.length) {
    const select = document.createElement("select");
    select.id = inputId;
    select.name = row.name;
    for (const option of row.values) {
      const element = document.createElement("option");
      element.value = option;
      element.textContent = option;
      select.append(element);
    }
    select.value = row.value;
    select.disabled = viewingPast;
    select.addEventListener("change", () => void commit(row.name, select.value));
    control = select;
  } else {
    const input = document.createElement("input");
    input.id = inputId;
    input.name = row.name;
    input.value = row.draft || row.value;
    input.autocomplete = "off";
    input.spellcheck = false;
    input.inputMode = "decimal";
    input.disabled = viewingPast;
    input.classList.toggle("dirty", row.draft !== "");
    // Only on `change`, not on every keystroke: re-rendering mid-typing would
    // steal focus and make a half-typed number look like a commit.
    input.addEventListener("change", () => void commit(row.name, input.value));
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        void commit(row.name, input.value);
      }
      if (event.key === "Escape") {
        panel = cancelEdit(panel, row.name);
        renderParameters();
      }
    });
    control = input;
  }

  field.append(control);
  if (row.unit) {
    const unit = document.createElement("span");
    unit.className = "parameter-unit";
    unit.textContent = row.unit;
    field.append(unit);
  }

  const meta = document.createElement("div");
  meta.className = "parameter-meta";
  const range = document.createElement("span");
  range.className = "tag";
  range.textContent = `范围 ${row.range}`;
  const type = document.createElement("span");
  type.className = "tag";
  type.textContent = `类型 ${row.type}`;
  meta.append(range, type);

  wrap.append(head, meaning, field, meta);

  if (row.refusal) {
    const refusal = document.createElement("p");
    refusal.className = "parameter-refusal";
    refusal.setAttribute("role", "alert");
    // The message already names the legal range (both the local check and the
    // server's refusal do), so it is never repeated here.
    refusal.textContent = row.refusal.message;
    wrap.append(refusal);
  }

  // A record-tier verdict belongs on the row it is about: the acceptance
  // criterion is that the user sees it beside the parameter they just changed,
  // without going looking for a check to run.  It is a note, not a refusal —
  // the value was accepted, it is just below this family's suggested floor.
  const hint = latest ? rowHint(row.name, latest.violations) : null;
  if (hint !== null) {
    const note = document.createElement("p");
    note.className = "parameter-dfm";
    note.setAttribute("aria-live", "polite");
    note.textContent = hint;
    wrap.append(note);
  }

  return wrap;
}

/**
 * The warning that the other channel wrote first (ADR-0008).
 *
 * Nothing here decides which value is live — the server already applied the
 * later write. The panel only has to say so, and say which change it overrode,
 * because a user who cannot tell which number won will not trust either one.
 */
function renderConflict(): void {
  const notice = conflictNotice(panel);
  conflictEl.hidden = notice === null;
  if (!notice) return;

  conflictEl.innerHTML = "";
  const head = document.createElement("div");
  head.className = "conflict-head";
  const title = document.createElement("strong");
  title.textContent = "两条通道几乎同时改了这个设计:本次修改生效";
  const dismiss = document.createElement("button");
  dismiss.type = "button";
  dismiss.textContent = "知道了";
  dismiss.addEventListener("click", () => {
    panel = acknowledgeConflict(panel);
    renderConflict();
  });
  head.append(title, dismiss);

  const message = document.createElement("p");
  message.textContent = notice.message;

  conflictEl.append(head, message);

  if (notice.lines.length > 0) {
    const list = document.createElement("ul");
    for (const line of notice.lines) {
      const item = document.createElement("li");
      const changed = Object.entries(line.changed)
        .map(([key, value]) => `${key} → ${value}`)
        .join(",");
      item.textContent = `第 ${line.sequence} 版(${line.source}):${changed}${
        line.mass ? ` · 重量 ${line.mass}` : ""
      }`;
      list.append(item);
    }
    conflictEl.append(list);
  }
}

/** Read the container again, so its "N 条变更 · 第 M 版" line keeps up with the record. */
async function refreshRfq(recordId: string): Promise<void> {
  try {
    rfq = fromServer(await fetchRfq(recordId));
    renderRfq();
  } catch {
    // The RFQ line is a label, not the design: a stale one is better than
    // wiping the panel over a commercial-only read.
  }
}

async function refreshHistory(recordId: string): Promise<void> {
  history = refreshed(history, await fetchHistory(recordId));
  renderHistory();
}

/**
 * Read the cross-RFQ unmet-requirement report (ADR-0016).
 *
 * Deliberately allowed to fail without touching the RFQ panel: the report is a
 * product-level view, and losing it must not cost the user the design they were
 * working on.
 */
async function refreshUnmetReport(): Promise<void> {
  try {
    unmetReport = fromSummary(await fetchUnmetSummary());
  } catch {
    // Keep whatever was read last: a stale gap list is more useful than none.
    return;
  }
  renderUnmetReport();
}

/**
 * The template-gap report: what each family was asked for and could not express.
 *
 * This is the field's second purpose (ADR-0016): 「两个部件族各自缺什么特征」 is
 * what template work should be prioritised from, and that question can only be
 * answered across RFQs.  Grouping is exact — a phrase with a count, not a
 * clustering — because merging near matches here would be the fuzzy matching
 * the refusal path exists to avoid.
 */
function renderUnmetReport(): void {
  unmetSummaryLineEl.textContent = summaryLine(unmetReport);
  unmetExportEl.href = unmetReport.csvHref;
  unmetFamiliesEl.innerHTML = "";

  for (const family of unmetReport.families) {
    const block = document.createElement("div");
    block.className = "unmet-family";

    const head = document.createElement("p");
    head.className = "unmet-family-head";
    head.textContent = `${family.templateId} · ${family.count} 条`;
    block.append(head);

    const list = document.createElement("ul");
    list.className = "violations";
    for (const phrase of family.phrases) {
      const item = document.createElement("li");
      item.className = "violation";
      const text = document.createElement("strong");
      text.textContent = phrase.text;
      const count = document.createElement("span");
      count.textContent = `被问过 ${phrase.count} 次`;
      item.append(text, count);
      list.append(item);
    }
    block.append(list);
    unmetFamiliesEl.append(block);
  }
}

/**
 * The history panel: every line of the record, where it came from, what it cost,
 * and a way back to any position.
 *
 * The log is the truth and this is its view, so nothing here decides what is
 * undoable — `canUndo` / `canRedo` report what the server recovered by replaying.
 */
function renderHistory(): void {
  changesEl.innerHTML = "";

  const selected = selectedEntry(history);
  const viewingPast = isViewingHistory(history);
  backToLatestEl.hidden = !viewingPast;
  undoEl.disabled = !canUndo(history);
  redoEl.disabled = !canRedo(history);

  if (history.rows.length === 0) {
    logHintEl.textContent = "";
    return;
  }

  logHintEl.textContent = viewingPast
    ? `正在查看第 ${selected?.position} 条变更之后的状态;设计本身没有被改动。`
    : "按时间顺序,最新在最下。点任意一条可把设计回放到那一刻。";
  logHintEl.dataset.tone = viewingPast ? "history" : "";

  for (const row of history.rows) {
    const item = document.createElement("li");
    item.className = "change";
    if (row.position === history.selected) item.classList.add("selected");
    if (row.isMilestone) item.classList.add("milestone");

    const head = document.createElement("div");
    head.className = "change-head";

    const position = document.createElement("span");
    position.className = "change-position";
    position.textContent = `#${row.position}`;

    const channel = document.createElement("span");
    channel.className = "change-channel";
    channel.dataset.channel = row.sourceChannel;
    channel.textContent = row.channelLabel;

    const time = document.createElement("span");
    time.className = "change-time";
    time.textContent = row.recordedAt.replace("T", " ").replace("Z", " UTC");

    head.append(position, channel, time);

    const body = document.createElement("div");
    body.className = "change-body";
    if (row.isMilestone) {
      body.textContent = `方案分界:${row.label ?? "(未命名)"}`;
    } else if (row.isRejection) {
      // The sentence and the reason, not "no change": a refusal is a fact worth
      // reading, and 「(模板默认值)」 would say the opposite (ADR-0016).
      body.textContent = row.sentence
        ? `「${row.sentence}」没能对应到可改的参数,未改动任何值。`
        : "没能对应到可改的参数,未改动任何值。";
      item.dataset.rejection = "true";
    } else {
      const edits = Object.entries(row.changed)
        .map(([key, value]) => `${key} → ${value}`)
        .join(", ");
      body.textContent = edits || "(模板默认值)";
      if (row.reverts !== null) {
        body.append(` · 针对 #${row.reverts}`);
      }
    }

    const meta = document.createElement("div");
    meta.className = "change-meta";
    meta.textContent = massSentence(row.massBefore, row.massAfter, row.isMilestone || row.isRejection);
    if (row.isMilestone) meta.classList.add("no-change");

    const jump = document.createElement("button");
    jump.type = "button";
    jump.className = "change-jump";
    jump.textContent = row.position === history.selected ? "正在显示" : "回放到这里";
    jump.disabled = row.position === history.selected;
    jump.addEventListener("click", () => void jumpTo(row.position));

    item.append(head, body, meta, jump);
    changesEl.append(item);
  }

  changesEl.scrollTop = viewingPast ? 0 : changesEl.scrollHeight;
}

/**
 * "重量 56.74 g → 103.66 g(增加 46.92 g)" — the cost of a change, in the words
 * the customer's question ("why is this wall 2.5 mm") actually needs.
 */
function massSentence(before: number | null, after: number | null, isMarker: boolean): string {
  if (before === null && after === null) return "重量不可用(缺密度)";
  if (before === null) return `重量 ${formatMass(after)}`;
  if (after === null) return `重量 ${formatMass(before)} → 不可用`;
  if (isMarker || Math.abs(after - before) < 0.005) {
    return `重量 ${formatMass(after)}(未变化)`;
  }
  const delta = after - before;
  const verb = delta > 0 ? "增加" : "减少";
  return `重量 ${formatMass(before)} → ${formatMass(after)}(${verb} ${formatMass(Math.abs(delta))})`;
}

function formatMass(value: number | null): string {
  return value === null ? "不可用" : `${value.toFixed(2)} g`;
}

function renderDetails(current: Revision): void {
  measurementsEl.innerHTML = "";
  // The BOM's rows are decided in `bomView` — including the two claims that
  // matter most here: no number at all when the density is missing (ADR-0018),
  // and the envelope always labelled an axis-aligned bounding box (ADR-0020).
  for (const row of bomRows(current.bom)) {
    const dt = document.createElement("dt");
    dt.textContent = row.term;
    if (row.pending) dt.classList.add("pending");
    const dd = document.createElement("dd");
    dd.textContent = row.value;
    if (row.pending) dd.classList.add("pending");
    measurementsEl.append(dt, dd);
  }
  const engineTerm = document.createElement("dt");
  engineTerm.textContent = "引擎";
  const engineValue = document.createElement("dd");
  engineValue.textContent = current.engine_version;
  measurementsEl.append(engineTerm, engineValue);
}

function renderViolations(current: Revision): void {
  violationsEl.innerHTML = "";
  selectedViolation = null;

  // Where the model on screen came from.  A record-tier change (the draft angle,
  // ADR-0011) is answered without a rebuild, so the geometry — and therefore the
  // wall verdict — is older than the parameters beside it.  Saying which revision
  // the model is keeps a stale-but-labelled answer honest, which is the promise
  // ADR-0013 makes; silently presenting it as current would break it.
  const age = geometryAge(current);

  // Which family's rules produced this verdict, and what that family's draft
  // floor was.  Without it a user switching families cannot tell that a
  // different number was applied — the list would simply look different for no
  // stated reason.
  const floor = draftFloor(panel.template);
  const family = familyLabel(current.template?.id ?? panel.template?.id);
  const basis =
    floor === null
      ? family
      : `${family} · 拔模下限 ${floor}°(本族模板声明)`;

  // Two lines, because they answer two different questions: the summary is about
  // the parameters, the notice is about the model not having moved.
  dfmSummaryEl.textContent = `${basis}:${dfmSummary(current.violations, age)}`;
  const notice = recordTierNotice(age);
  dfmRecordTierEl.hidden = notice === null;
  dfmRecordTierEl.textContent = notice ?? "";

  if (current.violations.length === 0) {
    // Wording is deliberate (ADR-0021): these are design boundaries being
    // respected, not a passing grade.
    // The group line belongs to the violations that just went away, so it is
    // cleared here: leaving "1 条低于建议值" beside an empty list is the same
    // stale-claim failure as leaving an old model up.
    dfmFixesEl.textContent = "";
    dfmFixesEl.hidden = true;
    const emptyItem = document.createElement("li");
    emptyItem.className = "violation none";
    emptyItem.textContent = age.carried
      ? "拔模角按记录判定在范围内;壁厚结论来自上一版实测。"
      : "壁厚与拔模角都在本族建议范围内。";
    violationsEl.append(emptyItem);
    return;
  }

  // The fixes as a group: whether the advice is actionable at all.
  const fixLine = fixSummary(
    current.violations
      .map((violation) => violation.suggestion)
      .filter((suggestion): suggestion is NonNullable<typeof suggestion> => Boolean(suggestion)),
  );
  dfmFixesEl.textContent = fixLine ?? "";
  dfmFixesEl.hidden = fixLine === null;

  // `violationRows` shadows nothing here, but naming the result `rows` would
  // collide with the panel's own row builder, so the two stay distinct.
  for (const row of violationRows(current.violations)) {
    violationsEl.append(violationItem(row, age));
  }
}

/**
 * One list row, selectable when — and only when — the model has a patch for it.
 *
 * A row with no patch (the draft rule judges a parameter) is still rendered, but
 * not made clickable: a button that highlights nothing teaches the user that
 * clicking is pointless.
 *
 * A row whose verdict belongs to an older build says so, because a thin wall
 * measured at revision 2 is not a statement about the draft angle just typed at
 * revision 3 — and only the label can tell the two apart.
 */
function violationItem(row: ViolationRow, age: GeometryAge): HTMLLIElement {
  const item = document.createElement("li");
  item.className = "violation";
  item.dataset.violationId = row.id;

  const inherited = isInherited(row.rule, age);
  if (inherited) item.dataset.inherited = "true";

  const head = document.createElement("button");
  head.type = "button";
  head.className = "violation-head";
  head.textContent = row.summary;

  const detail = document.createElement("span");
  detail.className = "violation-detail";
  detail.textContent = inherited
    ? `${row.detail}(这条结论来自第 ${age.measuredAt} 版的模型,本次改动没有重建)`
    : row.detail;

  const where = document.createElement("code");
  where.textContent = row.location;

  item.append(head, detail, where);

  // The fix, and its measured cost, on one line beside the change.  This is the
  // sentence ADR-0007 calls product value, so it is not folded into `detail`.
  if (row.fix) {
    const fix = document.createElement("div");
    fix.className = "violation-fix";

    if (row.fix.changeText) {
      const change = document.createElement("span");
      change.className = "fix-change";
      change.textContent = row.fix.changeText;
      fix.append(change);
    }
    if (row.fix.costText) {
      const cost = document.createElement("span");
      cost.className = "fix-cost";
      cost.textContent = row.fix.costText;
      fix.append(cost);
    }

    // No button when the template's own ranges could not clear the rule: a
    // control that would do nothing teaches the user clicking is pointless.
    if (row.fix.adoptable) {
      const adopt = document.createElement("button");
      adopt.type = "button";
      adopt.className = "action fix-adopt";
      adopt.textContent = "采纳这条改法";
      adopt.addEventListener("click", () => {
        void adoptThisFix(row.fix!);
      });
      fix.append(adopt);
    }

    item.append(fix);
  }

  if (row.highlighted) {
    head.classList.add("locationable");
    head.title = "在模型上指出位置";
    head.addEventListener("click", () => pickViolation(row.id));
  } else {
    head.disabled = true;
    item.dataset.highlight = "none";
  }

  return item;
}

/**
 * Apply one suggestion, which is an ordinary change with a recorded origin.
 *
 * Serialised on the same queue as a parameter edit: the engine builds one
 * revision at a time (ADR-0009), and an adoption racing a typed edit would let
 * one of them be built from a state the other had already replaced.
 */
async function adoptThisFix(fix: NonNullable<ViolationRow["fix"]>): Promise<void> {
  if (!latest) return;
  if (!fix.adoptable || Object.keys(fix.changes).length === 0) return;

  const recordId = latest.record_id;
  const revision = latest.revision;
  const run = queue.then(async () => {
    // The rows on screen describe `revision`, so the preview says the next one
    // is building rather than leaving the old model looking current.
    setPreview(startLoading(preview, revision + 1));
    try {
      const updated = await adoptFix({
        record_id: recordId,
        base_revision: revision,
        changes: fix.changes,
        violation_id: fix.violationId,
      });
      latest = updated;
      panel = applied(panel, updated);
      present(updated);
      if (updated.conflict) panel = acknowledgeConflict(panel);
      await refreshHistory(updated.record_id);
      await refreshRfq(updated.record_id);
      renderAll();
    } catch (error) {
      // A refused adoption changed nothing on the server, so the panel stays on
      // the revision it was showing and only the reason is new.
      const failure =
        error instanceof ApiFailure
          ? error.failure
          : { kind: "network", message: (error as Error).message };
      setPreview(failed(preview, failure, revision + 1));
    }
  });
  queue = run.catch(() => undefined);
  await run;
}

/**
 * Pick a row: the list marks itself and the viewer lights the matching patch.
 *
 * Both directions use the same id and material name, so there is no mapping
 * table to drift — the string in the GLB is the string on the row.
 */
function pickViolation(id: string): void {
  selectedViolation = selectViolation(selectedViolation, id);
  applyHighlight();
  markSelectedRow();
}

function applyHighlight(): void {
  if (!viewer) return;
  const violations = preview.status === "ready" ? preview.violations : [];
  viewer.highlight(activeHighlightMaterials(violations, selectedViolation));
}

function markSelectedRow(): void {
  for (const item of violationsEl.querySelectorAll<HTMLLIElement>("li.violation")) {
    const picked = item.dataset.violationId === selectedViolation;
    item.classList.toggle("selected", picked);
    const head = item.querySelector<HTMLButtonElement>("button.violation-head");
    if (head && item.dataset.highlight !== "none") {
      head.setAttribute("aria-pressed", String(picked));
    }
  }
}

// -- actions --------------------------------------------------------------

async function commit(name: string, value: string): Promise<void> {
  // The same commit can arrive twice (`change` then Enter, for instance).
  // `shouldSend` is what keeps one edit from reaching the record twice — and
  // from appending a change nobody made.
  if (!shouldSend(panel, name, value)) return;

  // Serialised: this edit is queued behind whatever is already building, so a
  // quick second edit is not dropped and the record receives both in order.
  const run = queue.then(() => sendEdit(name, value));
  queue = run.catch(() => undefined);
  await run;
}

async function sendEdit(name: string, value: string): Promise<void> {
  panel = beginEdit(panel, name, value);
  const request = submitEdit(panel, name);
  if (!request) {
    // Refused locally: the range is already on the row, nothing was sent, and
    // the record is untouched.
    renderParameters();
    return;
  }

  panel = sending(panel);

  // A draft-only change is answered from the record, so the model stays exactly
  // as it is — blanking it would flicker the preview and suggest a rebuild that
  // is not going to happen (ADR-0011's record tier is the whole reason).  Any
  // other change is about to replace the geometry, so the old model must come
  // down rather than sit there looking current (ADR-0013).
  const stays = keepsModelWhilePending(preview, {
    names: Object.keys(request.changes),
    lastBuiltUrl: latest?.glb_url ?? null,
  });
  if (!stays) {
    setPreview(startLoading(preview, panel.pending));
  } else {
    previewStatusEl.textContent = "按记录判定中…";
    previewStatusEl.dataset.tone = "loading";
  }
  renderParameters();

  try {
    const updated = await changeParameters(request);
    latest = updated;
    panel = applied(panel, updated);
    present(updated);
    await refreshHistory(updated.record_id);
    await refreshRfq(updated.record_id);
    renderAll();
  } catch (error) {
    const failure =
      error instanceof ApiFailure
        ? error.failure
        : { kind: "network", message: (error as Error).message };
    // The panel must go back to the value that actually exists, so the row never
    // keeps showing a number the record does not have.
    panel = refused(panel, failure);
    setPreview(failed(preview, failure, panel.revision + 1));
    renderAll();
  }
}

/**
 * Adopt a revision wholesale: it is the state the record replays to.
 *
 * Replay is a *deliberate* jump to a past position, so unlike a late reply it is
 * allowed to move the panel backwards; `history` is what marks the panel
 * read-only while it is showing anything but the head.
 */
function adopt(revision: Revision): PanelState {
  const template = panel.template;
  return template ? opened(panel, template, revision) : panel;
}

/** Render a revision — current or replayed — as the design on screen. */
function present(revision: Revision): void {
  setPreview(
    succeeded(preview, {
      revision: revision.revision,
      glbUrl: revision.glb_url,
      envelopeMm: revision.envelope_mm,
      // The geometry-tier violations travel with the revision being shown, so a
      // replayed position highlights its own thin walls, not the latest one's.
      violations: revision.violations,
    }),
  );
  renderDetails(revision);
  renderViolations(revision);
}

function reportFailure(error: unknown, attemptedRevision: number | null): void {
  const failure =
    error instanceof ApiFailure
      ? error.failure
      : { kind: "network", message: (error as Error).message };
  setPreview(failed(preview, failure, attemptedRevision));
  parameterErrorEl.hidden = false;
  parameterErrorEl.textContent = failure.message;
  renderParameters();
}

async function jumpTo(position: number): Promise<void> {
  if (!latest) return;

  history = withSelection(history, position);
  const target = replayTarget(history);
  if (target === null) return;

  setPreview(startLoading(preview, target));
  try {
    const past = await replayTo(latest.record_id, target);
    // `latest` is deliberately left alone: the record's head did not move.
    panel = adopt(past);
    present(past);
    renderParameters();
    renderHistory();
  } catch (error) {
    reportFailure(error, target);
  }
}

async function backToLatest(): Promise<void> {
  if (!latest) return;
  const head = latestPosition(history);
  if (head === null) return;
  await jumpTo(head);
}

async function performUndo(): Promise<void> {
  if (!latest) return;
  const recordId = latest.record_id;
  setPreview(startLoading(preview, latest.revision + 1));
  try {
    const next = await undoRecord(recordId);
    latest = next;
    panel = adopt(next);
    present(next);
    renderParameters();
    await refreshHistory(recordId);
    await refreshRfq(recordId);
  } catch (error) {
    reportFailure(error, latest.revision + 1);
  }
}

async function performRedo(): Promise<void> {
  if (!latest) return;
  const recordId = latest.record_id;
  setPreview(startLoading(preview, latest.revision + 1));
  try {
    const next = await redoRecord(recordId);
    latest = next;
    panel = adopt(next);
    present(next);
    renderParameters();
    await refreshHistory(recordId);
    await refreshRfq(recordId);
  } catch (error) {
    reportFailure(error, latest.revision + 1);
  }
}

async function markMilestone(): Promise<void> {
  if (!latest) return;
  const label = window.prompt("给这个方案起个名字(在历史里用来定位):");
  if (label === null) return;
  const trimmed = label.trim();
  if (!trimmed) {
    parameterErrorEl.hidden = false;
    parameterErrorEl.textContent = "方案分界需要一个名字,否则历史里无法定位到它。";
    return;
  }

  const recordId = latest.record_id;
  try {
    const next = await addMilestone(recordId, trimmed);
    latest = next;
    panel = adopt(next);
    present(next);
    renderParameters();
    await refreshHistory(recordId);
    await refreshRfq(recordId);
  } catch (error) {
    reportFailure(error, latest.revision + 1);
  }
}

async function openTemplate(chosen: Template): Promise<void> {
  // A new design: drafts, refusals, a conflict notice, the log and the preview
  // all belong to the old one and must not leak into this part family.  Written
  // out field by field rather than trusting one helper, because the failure this
  // prevents is silent: a bracket's 140 mm length arriving in an enclosure.
  panel = emptyPanel();
  history = emptyHistory();
  // A proposal belongs to the family it was computed against; carrying it into a
  // new design would offer to apply another family's parameters.
  nl = emptyNl();
  latest = null;
  rfq = null;
  selectedViolation = null;
  rfqErrorEl.hidden = true;
  parameterErrorEl.hidden = true;
  measurementsEl.innerHTML = "";
  violationsEl.innerHTML = "";
  dfmSummaryEl.textContent = "";
  logHintEl.textContent = "";
  // The picker is re-rendered so the active family moves immediately, even if the
  // creation below is slow or fails.  It reads the cached list, so a failed
  // re-fetch cannot empty the picker and strand the user on one family.
  renderTemplates(families);
  renderHistory();
  renderAll();
  setPreview(startLoading(preview, 1));

  try {
    // Create through the design route: it makes the RFQ and its one design in
    // the same call (ADR-0024) and answers with the design itself, so the first
    // revision is on screen without a second derivation.  It also does not
    // require a customer name before the user has typed one — the RFQ panel
    // fills that in afterwards, and an *unnamed* customer is the only shape that
    // works: supplying `customer: {name: ""}` is treated as a claim and refused,
    // which used to fail the whole creation and leave the user with no design.
    const created = await createRecord(chosen.id);
    const document = await fetchRfq(created.record_id);
    rfq = fromServer(document);
    latest = created;
    panel = opened(panel, chosen, created);
    renderRfq();
    present(created);
    await refreshHistory(created.record_id);
    renderAll();
  } catch (error) {
    reportFailure(error, 1);
  }
}

/**
 * The family picker: both families side by side, each with its own numbers.
 *
 * The two lines under a name are the facts that actually differ — parameter count
 * and the minimum draft angle — so a user can tell the families apart before
 * clicking, and so the numbers quoted here are this family's own.  Choosing the
 * family already open is not a switch: wiping a design because someone clicked
 * the active button would make it a hazard.
 */
function renderTemplates(templates: Template[]): void {
  const activeId = panel.template?.id ?? null;
  templatesEl.innerHTML = "";

  for (const choice of familyChoices(templates, activeId)) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "template";
    button.dataset.familyId = choice.id;
    button.classList.toggle("active", choice.active);
    button.setAttribute("aria-pressed", String(choice.active));

    const name = document.createElement("span");
    name.className = "template-name";
    name.textContent = choice.name;

    const meta = document.createElement("small");
    meta.className = "template-meta";
    meta.textContent = choice.summary;

    const code = document.createElement("code");
    code.className = "template-code";
    code.textContent = choice.orderCodePattern || "无订货码";
    code.title = "订货码形状:改这些参数才能被这个料号指定";

    button.append(name, meta, code);
    button.addEventListener("click", () => {
      const chosen = templates.find((entry) => entry.id === choice.id);
      if (!chosen) return;
      if (!isSwitch(activeId, chosen.id)) return;
      void openTemplate(chosen);
    });
    templatesEl.append(button);
  }
}

/** The family name for a template id, so a panel heading can name it. */
function familyLabel(id: string | undefined): string {
  if (!id) return "";
  const known = panel.template?.id === id ? panel.template.name : id;
  return known.includes("/") ? known.split("/")[0]!.trim() : known;
}

async function bootstrap(): Promise<void> {
  viewer = createViewer(canvas);

  undoEl.addEventListener("click", () => void performUndo());
  redoEl.addEventListener("click", () => void performRedo());
  milestoneEl.addEventListener("click", () => void markMilestone());
  backToLatestEl.addEventListener("click", () => void backToLatest());

  // The two RFQ forms write to the container, never to the change log.
  customerFormEl.addEventListener("submit", (event) => {
    event.preventDefault();
    void saveCustomer();
  });
  customerFormEl.querySelectorAll("input").forEach((input) => {
    input.addEventListener("change", () => void saveCustomer());
  });
  unmetFormEl.addEventListener("submit", (event) => {
    event.preventDefault();
    void addUnmet();
  });

  // The material form writes to the container too (ADR-0024/0018): a grade is
  // free text, the density is looked up or supplied, never guessed.
  materialFormEl.addEventListener("submit", (event) => {
    event.preventDefault();
    void saveMaterial();
  });
  for (const name of ["grade", "density"]) {
    const input = materialFormEl.elements.namedItem(name);
    if (input instanceof HTMLInputElement) {
      input.addEventListener("input", () => renderMaterial());
    }
  }
  materialPendingEl.addEventListener("click", () => void saveMaterial({ pending: true }));

  // The deliverable's two halves (ADR-0021): the switch decides *what is in* the
  // archive, the link performs the export. A disabled link is not followed —
  // the reason is printed beside it instead of a browser error page.
  deliverableIncludeEl.addEventListener("change", () => toggleDeliverableNote());
  deliverableExportEl.addEventListener("click", (event) => {
    if (deliverableExportEl.getAttribute("aria-disabled") === "true") {
      event.preventDefault();
    }
  });

  // The NL entry point: submit asks what the sentence means, which writes nothing.
  // Confirmation is a second, explicit click (`confirmMapping`) — the ticket's
  // "must be confirmed before it is applied" is this gap and nothing else.
  nlFormEl.addEventListener("submit", (event) => {
    event.preventDefault();
    void requestMapping();
  });
  const sentenceInput = nlFormEl.elements.namedItem("sentence");
  if (sentenceInput instanceof HTMLInputElement) {
    sentenceInput.addEventListener("input", () => {
      // A new sentence makes the old proposal stale; `typing` is what drops it,
      // so the panel can never confirm a mapping of words no longer in the box.
      nl = typing(nl, sentenceInput.value);
      renderNl();
    });
  }

  renderAll();

  try {
    const templates = await fetchTemplates();
    materialTable = await fetchMaterials();
    renderDensityTable();
    families = templates;
    renderTemplates(families);
    // The gap report is a product-level read: engine-free, and independent of
    // whichever family happens to open first.
    await refreshUnmetReport();
    // Open the first family so the page is usable on load, but leave both
    // offered: the picker is not a modal choice.
    const first = families[0];
    if (first) {
      await openTemplate(first);
      renderTemplates(families);
    }
  } catch (error) {
    const failure =
      error instanceof ApiFailure
        ? error.failure
        : { kind: "network", message: (error as Error).message };
    setPreview(failed(preview, failure));
    templatesEl.innerHTML = "";
    const message = document.createElement("p");
    message.className = "error";
    message.textContent = failure.message;
    templatesEl.append(message);
  }
}

void bootstrap();

// Dev-tools view of the page's state: the DOM is a pure function of these.
// `selectedViolation` rides along so the list→model link can be inspected
// without guessing which row is lit.
Object.defineProperty(window, "__aidc", {
  get: () => ({ panel, preview, history, latest, rfq, selectedViolation, nl }),
});
