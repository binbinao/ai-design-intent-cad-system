/**
 * The page: template picker, parameter panel, preview, DFM panel, change log.
 *
 * The structure exists to make the guardrails visible in the UI:
 *
 *  - the preview area says "loading" while a derivation runs and shows a spinner
 *    over *nothing*, never the previous model;
 *  - on failure it shows the server's reason and keeps the canvas empty;
 *  - the envelope is labelled as an axis-aligned bounding box wherever it is
 *    shown (ADR-0020);
 *  - violations are worded as "below the suggested value", never as failures
 *    (ADR-0021).
 */

import {
  ApiFailure,
  addMilestone,
  addUnmetRequirement,
  changeParameters,
  createRecord,
  editCustomer,
  fetchHistory,
  fetchRfq,
  fetchTemplates,
  redo as redoRecord,
  replayTo,
  undo as undoRecord,
  type ParameterSpec,
  type Revision,
  type Template,
} from "./api";
import {
  canRedo,
  canUndo,
  emptyHistory,
  historyFromServer,
  isViewingHistory,
  latestPosition,
  replayTarget,
  selectedEntry,
  withSelection,
  type HistoryPanel,
} from "./historyPanel";
import {
  activeHighlightMaterials,
  geometryCheck,
  selectViolation,
  violationRows,
  type ViolationRow,
} from "./dfmPresentation";
import { empty, failed, startLoading, succeeded, visibleModel, type PreviewState } from "./previewState";
import { fromServer as rfqFromServer, summarise, type RfqReadModel } from "./rfqView";
import { createViewer, type Viewer } from "./viewer";

const root = document.querySelector<HTMLDivElement>("#app");
if (!root) throw new Error("#app missing");

root.innerHTML = `
  <header class="bar">
    <h1>概念模型</h1>
    <p class="sub">改一个参数,服务端就重新推导一次几何。</p>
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
      <h3 class="subhead">未满足需求</h3>
      <ul id="unmet-requirements" class="violations"></ul>
      <form id="unmet-form" class="parameter-form">
        <label class="parameter">
          <span class="parameter-name">这次没做到的</span>
          <input name="text" autocomplete="off" placeholder="例如:这里要加个卡扣" />
          <span class="parameter-hint">记在 RFQ 上,不进意图记录</span>
        </label>
      </form>
    </section>

    <section class="panel templates" aria-label="部件族模板">
      <h2>部件族</h2>
      <div id="templates" class="template-list"></div>
    </section>

    <section class="panel parameters" aria-label="参数">
      <h2>参数</h2>
      <p id="template-name" class="hint"></p>
      <form id="parameter-form" class="parameter-form"></form>
      <p id="parameter-error" class="error" role="alert" hidden></p>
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
      <p id="dfm-check" class="check-status"></p>
      <ul id="violations" class="violations"></ul>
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
  </main>
`;

const templatesEl = must<HTMLDivElement>("#templates");
const templateNameEl = must<HTMLParagraphElement>("#template-name");
const formEl = must<HTMLFormElement>("#parameter-form");
const parameterErrorEl = must<HTMLParagraphElement>("#parameter-error");
const previewStatusEl = must<HTMLSpanElement>("#preview-status");
const overlayEl = must<HTMLDivElement>("#preview-overlay");
const measurementsEl = must<HTMLDListElement>("#measurements");
const violationsEl = must<HTMLUListElement>("#violations");
const dfmSummaryEl = must<HTMLParagraphElement>("#dfm-summary");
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

let viewer: Viewer | null = null;
let template: Template | null = null;
let revision: Revision | null = null;
let rfq: RfqReadModel | null = null;
let preview: PreviewState = empty();
/** The history panel's state; the log is the truth, this is its view. */
let history: HistoryPanel = emptyHistory();
/** The revision the panel is currently showing, which may be a past one. */
let shown: Revision | null = null;
let inFlight = 0;
/** Which violation row the user picked; drives the patch lit up in the model. */
let selectedViolation: string | null = null;

function must<T extends Element>(selector: string): T {
  const found = document.querySelector<T>(selector);
  if (!found) throw new Error(`${selector} missing`);
  return found;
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
    return;
  }

  const summary = summarise(rfq);
  rfqDesignEl.textContent = `${summary.heading} · ${summary.designLine}`;

  const nameInput = customerFormEl.elements.namedItem("name") as HTMLInputElement | null;
  const contactInput = customerFormEl.elements.namedItem("contact") as HTMLInputElement | null;
  const noteInput = customerFormEl.elements.namedItem("note") as HTMLInputElement | null;
  if (nameInput) nameInput.value = rfq.customer.name;
  if (contactInput) contactInput.value = rfq.customer.contact;
  if (noteInput) noteInput.value = rfq.customer.note;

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
    body.textContent = entry.reason || "未说明原因";
    item.append(head, body);
    unmetEl.append(item);
  });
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
    rfq = rfqFromServer(await editCustomer(rfq.rfqId, fields));
    renderRfq();
  } catch (error) {
    const failure = error instanceof ApiFailure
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
    rfq = rfqFromServer(await addUnmetRequirement(rfq.rfqId, { text }));
    unmetFormEl.reset();
    renderRfq();
    // The design did not change, so the change log is deliberately not reloaded.
  } catch (error) {
    const failure = error instanceof ApiFailure
      ? error.failure
      : { kind: "network", message: (error as Error).message };
    rfqErrorEl.hidden = false;
    rfqErrorEl.textContent = failure.message;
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
    previewStatusEl.textContent = isViewingHistory(history)
      ? `正在查看第 ${preview.revision} 条之后的状态(非最新)`
      : `已更新到第 ${preview.revision} 版`;
    previewStatusEl.dataset.tone = isViewingHistory(history) ? "history" : "ready";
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
      const failure = error instanceof ApiFailure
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

function describeRange(spec: ParameterSpec): string {
  if (spec.values?.length) return spec.values.join(" / ");
  if (spec.min !== undefined && spec.max !== undefined) {
    return `${spec.min}–${spec.max} ${spec.unit}`;
  }
  return spec.unit;
}

function renderParameters(): void {
  if (!template || !shown) {
    formEl.innerHTML = "";
    return;
  }

  const viewingPast = isViewingHistory(history);
  templateNameEl.textContent = viewingPast
    ? `${template.name} · 正在查看第 ${shown.revision} 条之后的状态(只读)`
    : `${template.name} · 模板版本 ${template.version}`;
  formEl.innerHTML = "";

  for (const spec of template.parameters) {
    const id = `param-${spec.name}`;
    const label = document.createElement("label");
    label.htmlFor = id;
    label.className = "parameter";

    const name = document.createElement("span");
    name.className = "parameter-name";
    name.textContent = spec.name;

    const input = document.createElement("input");
    input.id = id;
    input.name = spec.name;
    input.value = shown.parameters[spec.name] ?? "";
    input.autocomplete = "off";
    input.spellcheck = false;
    // Editing while looking at a past revision would silently fork the record,
    // so the panel states the rule instead of quietly doing something surprising.
    input.disabled = viewingPast;
    input.addEventListener("change", () => void commit(spec.name, input.value));

    const hint = document.createElement("span");
    hint.className = "parameter-hint";
    hint.textContent = describeRange(spec);

    label.append(name, input, hint);
    formEl.append(label);
  }
}

async function commit(name: string, value: string): Promise<void> {
  if (!revision) return;

  parameterErrorEl.hidden = true;
  inFlight += 1;
  setPreview(startLoading(preview, revision.revision + 1));

  try {
    const next = await changeParameters(revision.record_id, { [name]: value });
    revision = next;
    showRevision(next);
    await refreshHistory(next.record_id);
  } catch (error) {
    // The form must go back to the value that actually exists, so it never shows
    // a number the design does not have.
    reportFailure(error, revision.revision + 1);
  } finally {
    inFlight -= 1;
  }
}

function renderDetails(current: Revision): void {
  const { bom } = current;
  measurementsEl.innerHTML = "";
  const rows: [string, string][] = [
    ["包络(轴对齐包围盒)", `${bom.envelope_mm.x} × ${bom.envelope_mm.y} × ${bom.envelope_mm.z} mm`],
    ["体积", `${bom.volume_mm3.toFixed(2)} mm³`],
    ["材料", bom.material_grade],
    ["密度", bom.density_g_cm3 === null ? "未提供" : `${bom.density_g_cm3} g/cm³ (${bom.density_source})`],
    ["重量", bom.mass_g === null ? "缺少密度,不可用" : `${bom.mass_g.toFixed(2)} g`],
    ["引擎", current.engine_version],
  ];
  for (const [term, value] of rows) {
    const dt = document.createElement("dt");
    dt.textContent = term;
    const dd = document.createElement("dd");
    dd.textContent = value;
    measurementsEl.append(dt, dd);
  }
}

function renderViolations(current: Revision): void {
  violationsEl.innerHTML = "";
  selectedViolation = null;

  if (current.violations.length === 0) {
    // Wording is deliberate (ADR-0021): these are design boundaries being
    // respected, not a passing grade.
    dfmSummaryEl.textContent = "没有参数低于建议值。";
    const emptyItem = document.createElement("li");
    emptyItem.className = "violation none";
    emptyItem.textContent = "壁厚与拔模角都在建议范围内。";
    violationsEl.append(emptyItem);
    return;
  }

  dfmSummaryEl.textContent =
    `本设计有 ${current.violations.length} 处参数低于建议值,位置与改法见下。`;

  const rows = violationRows(current.violations);
  for (const row of rows) {
    violationsEl.append(violationItem(row));
  }
}

/**
 * One list row, selectable when — and only when — the model has a patch for it.
 *
 * A row with no patch (the draft rule judges a parameter) is still rendered, but
 * not made clickable: a button that highlights nothing teaches the user that
 * clicking is pointless.
 */
function violationItem(row: ViolationRow): HTMLLIElement {
  const item = document.createElement("li");
  item.className = "violation";
  item.dataset.violationId = row.id;

  const head = document.createElement("button");
  head.type = "button";
  head.className = "violation-head";
  head.textContent = row.summary;

  const detail = document.createElement("span");
  detail.className = "violation-detail";
  detail.textContent = row.detail;

  const where = document.createElement("code");
  where.textContent = row.location;

  item.append(head, detail, where);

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

async function refreshHistory(recordId: string): Promise<void> {
  const payload = await fetchHistory(recordId);
  history = historyFromServer(payload);
  renderHistory();
}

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
    meta.textContent = massSentence(row.massBefore, row.massAfter, row.isMilestone);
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

async function jumpTo(position: number): Promise<void> {
  if (!revision) return;

  history = withSelection(history, position);
  const target = replayTarget(history);
  if (target === null) return;

  inFlight += 1;
  setPreview(startLoading(preview, target));
  try {
    const past = await replayTo(revision.record_id, target);
    showRevision(past);
    renderHistory();
  } catch (error) {
    reportFailure(error, target);
  } finally {
    inFlight -= 1;
  }
}

async function backToLatest(): Promise<void> {
  if (!revision) return;
  const latest = latestPosition(history);
  if (latest === null) return;
  await jumpTo(latest);
}

/** Render a revision — current or replayed — as the design on screen. */
function showRevision(next: Revision): void {
  shown = next;
  setPreview(succeeded(preview, {
    revision: next.revision,
    glbUrl: next.glb_url,
    envelopeMm: next.envelope_mm,
    // The geometry-tier violations travel with the revision being shown, so a
    // replayed position highlights its own thin walls, not the latest one's.
    violations: next.violations,
  }));
  renderParameters();
  renderDetails(next);
  renderViolations(next);
}

function reportFailure(error: unknown, attemptedRevision: number | null): void {
  const failure = error instanceof ApiFailure
    ? error.failure
    : { kind: "network", message: (error as Error).message };
  setPreview(failed(preview, failure, attemptedRevision));
  parameterErrorEl.hidden = false;
  parameterErrorEl.textContent = failure.message;
  renderParameters();
}

async function performUndo(): Promise<void> {
  if (!revision) return;
  inFlight += 1;
  setPreview(startLoading(preview, revision.revision + 1));
  try {
    const next = await undoRecord(revision.record_id);
    revision = next;
    showRevision(next);
    await refreshHistory(next.record_id);
  } catch (error) {
    reportFailure(error, revision.revision + 1);
  } finally {
    inFlight -= 1;
  }
}

async function performRedo(): Promise<void> {
  if (!revision) return;
  inFlight += 1;
  setPreview(startLoading(preview, revision.revision + 1));
  try {
    const next = await redoRecord(revision.record_id);
    revision = next;
    showRevision(next);
    await refreshHistory(next.record_id);
  } catch (error) {
    reportFailure(error, revision.revision + 1);
  } finally {
    inFlight -= 1;
  }
}

async function markMilestone(): Promise<void> {
  if (!revision) return;
  const label = window.prompt("给这个方案起个名字(在历史里用来定位):");
  if (label === null) return;
  const trimmed = label.trim();
  if (!trimmed) {
    parameterErrorEl.hidden = false;
    parameterErrorEl.textContent = "方案分界需要一个名字,否则历史里无法定位到它。";
    return;
  }

  inFlight += 1;
  try {
    const next = await addMilestone(revision.record_id, trimmed);
    revision = next;
    showRevision(next);
    await refreshHistory(next.record_id);
  } catch (error) {
    reportFailure(error, revision.revision + 1);
  } finally {
    inFlight -= 1;
  }
}

async function openTemplate(chosen: Template): Promise<void> {
  template = chosen;
  parameterErrorEl.hidden = true;
  rfqErrorEl.hidden = true;
  formEl.innerHTML = "";
  measurementsEl.innerHTML = "";
  violationsEl.innerHTML = "";
  changesEl.innerHTML = "";
  logHintEl.textContent = "";
  revision = null;
  shown = null;
  rfq = null;
  history = emptyHistory();
  renderHistory();
  setPreview(startLoading(preview, 1));

  try {
    // Create through the design route: it makes the RFQ and its one design in
    // the same directory (ADR-0024), and unlike `POST /api/rfqs` it does not
    // require a customer name before the user has typed one — the RFQ panel
    // fills that in afterwards.
    const created = await createRecord(chosen.id);
    const r = await fetchRfq(created.record_id);
    rfq = rfqFromServer(r);
    revision = created;
    renderRfq();
    showRevision(created);
    await refreshHistory(created.record_id);
  } catch (error) {
    reportFailure(error, 1);
  }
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

  try {
    const templates = await fetchTemplates();
    templatesEl.innerHTML = "";
    for (const entry of templates) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "template";
      button.textContent = entry.name;
      button.addEventListener("click", () => {
        templatesEl.querySelectorAll(".template").forEach((node) => {
          node.classList.toggle("active", node === button);
        });
        void openTemplate(entry);
      });
      templatesEl.append(button);
    }
    const first = templatesEl.querySelector<HTMLButtonElement>(".template");
    if (first) first.click();
  } catch (error) {
    const failure = error instanceof ApiFailure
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

// Keep the compiler honest about the state variable while making it visible in
// dev tools: the UI never renders from anything but `preview` + `revision`.
Object.defineProperty(window, "__aidc", {
  get: () => ({ preview, revision, shown, history, inFlight }),
});
