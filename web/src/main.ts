/**
 * The page: RFQ container, template picker, parameter panel, preview, DFM panel,
 * change log.
 *
 * Three things must be visible and must not blur into each other:
 *
 *  - the RFQ is commercial data, the intent record is the design (ADR-0024), and
 *    the RFQ panel says out loud which design belongs to this RFQ;
 *  - the parameter panel lists *every* parameter the template declares, each
 *    with its label, meaning, type, legal range and unit, and each one editable;
 *  - a row's input shows the recorded value, with the user's draft beside it, so
 *    a number on screen is never a number the design does not have.
 *
 * Everything decided here is formatting and wiring; the decisions themselves are
 * in `parameterPanel.ts` / `changeLog.ts` / `previewState.ts` / `rfqView.ts`,
 * which are the only places with tests.
 */

import {
  ApiFailure,
  addUnmetRequirement,
  changeParameters,
  createRfq,
  editCustomer,
  fetchChanges,
  fetchRevision,
  fetchRfq,
  fetchTemplates,
  type Revision,
} from "./api";
import { changeLines, emptyLog, received, type LogState } from "./changeLog";
import {
  activeHighlightMaterials,
  geometryCheck,
  selectViolation,
  violationRows,
  type ViolationRow,
} from "./dfmPresentation";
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
import {
  empty,
  failed,
  startLoading,
  succeeded,
  visibleModel,
  type PreviewState,
} from "./previewState";
import { fromServer, summarise, type RfqReadModel } from "./rfqView";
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
      <p id="pending-note" class="pending-note" hidden></p>
      <div id="conflict" class="conflict" role="alert" hidden></div>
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
      <p id="dfm-check" class="check-status"></p>
      <ul id="violations" class="violations"></ul>
    </section>

    <section class="panel log" aria-label="意图记录">
      <h2>意图记录</h2>
      <ol id="changes" class="changes"></ol>
    </section>
  </main>
`;

const templatesEl = must<HTMLDivElement>("#templates");
const templateNameEl = must<HTMLParagraphElement>("#template-name");
const pendingNoteEl = must<HTMLParagraphElement>("#pending-note");
const conflictEl = must<HTMLDivElement>("#conflict");
const parameterListEl = must<HTMLDivElement>("#parameter-list");
const previewStatusEl = must<HTMLSpanElement>("#preview-status");
const overlayEl = must<HTMLDivElement>("#preview-overlay");
const measurementsEl = must<HTMLDListElement>("#measurements");
const violationsEl = must<HTMLUListElement>("#violations");
const dfmSummaryEl = must<HTMLParagraphElement>("#dfm-summary");
const dfmCheckEl = must<HTMLParagraphElement>("#dfm-check");
const changesEl = must<HTMLOListElement>("#changes");
const canvas = must<HTMLCanvasElement>("#canvas");
const rfqDesignEl = must<HTMLParagraphElement>("#rfq-design");
const customerFormEl = must<HTMLFormElement>("#customer-form");
const rfqErrorEl = must<HTMLParagraphElement>("#rfq-error");
const unmetEl = must<HTMLUListElement>("#unmet-requirements");
const unmetFormEl = must<HTMLFormElement>("#unmet-form");

const templatesById = new Map<string, Template>();

let viewer: Viewer | null = null;
let panel: PanelState = emptyPanel();
let preview: PreviewState = empty();
let log: LogState = emptyLog();
let latest: Revision | null = null;
let rfq: RfqReadModel | null = null;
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
  renderLog();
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
    previewStatusEl.textContent = `已更新到第 ${preview.revision} 版`;
    previewStatusEl.dataset.tone = "ready";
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

function renderParameters(): void {
  const template = panel.template;
  templateNameEl.textContent = template
    ? `${template.name} · 模板版本 ${template.version}`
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

function parameterRow(row: Row): HTMLElement {
  const wrap = document.createElement("div");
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

  return wrap;
}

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

function renderLog(): void {
  changesEl.innerHTML = "";
  for (const line of changeLines(log)) {
    const item = document.createElement("li");
    item.className = "change";

    const head = document.createElement("div");
    head.className = "change-head";
    const sequence = document.createElement("span");
    sequence.textContent = `#${line.sequence} · ${line.at}`;
    const source = document.createElement("span");
    source.className = "change-source";
    source.dataset.channel = line.channel;
    source.textContent = line.source;
    head.append(sequence, source);

    const body = document.createElement("div");
    body.className = "change-body";
    line.changed.forEach((entry, index) => {
      if (index > 0) body.append(document.createTextNode("、"));
      const name = document.createElement("span");
      name.className = "name";
      name.textContent = `${entry.name} → `;
      const value = document.createElement("span");
      value.textContent = entry.value;
      body.append(name, value);
    });

    const meta = document.createElement("div");
    meta.className = "change-meta";
    meta.textContent = line.mass ? `重量 ${line.mass}` : "重量不可用";

    item.append(head, body, meta);
    changesEl.append(item);
  }
  changesEl.scrollTop = changesEl.scrollHeight;
}

function renderDetails(current: Revision): void {
  const { bom } = current;
  measurementsEl.innerHTML = "";
  const entries: [string, string][] = [
    ["包络(轴对齐包围盒)", `${bom.envelope_mm.x} × ${bom.envelope_mm.y} × ${bom.envelope_mm.z} mm`],
    ["体积", `${bom.volume_mm3.toFixed(2)} mm³`],
    ["材料", bom.material_grade],
    [
      "密度",
      bom.density_g_cm3 === null
        ? "未提供"
        : `${bom.density_g_cm3} g/cm³ (${bom.density_source})`,
    ],
    ["重量", bom.mass_g === null ? "缺少密度,不可用" : `${bom.mass_g.toFixed(2)} g`],
    ["引擎", current.engine_version],
  ];
  for (const [term, value] of entries) {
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

  // `violationRows` shadows nothing here, but naming the result `rows` would
  // collide with the panel's own row builder, so the two stay distinct.
  for (const row of violationRows(current.violations)) {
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
  setPreview(startLoading(preview, panel.pending));
  renderParameters();

  try {
    const updated = await changeParameters(request);
    latest = updated;
    panel = applied(panel, updated);
    log = received(log, await fetchChanges(updated.record_id));
    setPreview(
      succeeded(preview, {
        revision: updated.revision,
        glbUrl: updated.glb_url,
        envelopeMm: updated.envelope_mm,
        // The verdict arrived with this geometry, so the list and the model
        // are about the same revision — never the previous one's patches.
        violations: updated.violations,
      }),
    );
    renderDetails(updated);
    renderViolations(updated);
    renderAll();
  } catch (error) {
    const failure =
      error instanceof ApiFailure
        ? error.failure
        : { kind: "network", message: (error as Error).message };
    panel = refused(panel, failure);
    setPreview(failed(preview, failure, panel.revision + 1));
    renderAll();
  }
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
    // The design did not change, so the change log is deliberately not reloaded.
  } catch (error) {
    const failure =
      error instanceof ApiFailure
        ? error.failure
        : { kind: "network", message: (error as Error).message };
    rfqErrorEl.hidden = false;
    rfqErrorEl.textContent = failure.message;
  }
}

async function openTemplate(chosen: Template): Promise<void> {
  panel = emptyPanel();
  log = emptyLog();
  latest = null;
  rfq = null;
  rfqErrorEl.hidden = true;
  measurementsEl.innerHTML = "";
  violationsEl.innerHTML = "";
  renderAll();
  setPreview(startLoading(preview, 1));

  try {
    // Create through the container route: the RFQ is the document the user is
    // making, and its design comes out of the same call. Left unnamed on
    // purpose — the user has not told us who the customer is yet, and the
    // panel says so rather than blocking the design behind a required field.
    // (#6 fix: sending `customer: {name: ""}` is refused and fails the whole
    // creation, so the field is omitted entirely.)
    const created = await createRfq(chosen.id);
    const document = await fetchRfq(created.rfq_id);
    rfq = fromServer(document);
    const revision = await fetchRevision(document.design.read_url);
    latest = revision;
    panel = opened(panel, chosen, revision);
    log = received(log, await fetchChanges(revision.record_id));
    // The violations travel with the revision that produced them: the wall
    // check is geometry-tier (ADR-0011), so there is no verdict before this.
    setPreview(
      succeeded(preview, {
        revision: revision.revision,
        glbUrl: revision.glb_url,
        envelopeMm: revision.envelope_mm,
        violations: revision.violations,
      }),
    );
    renderDetails(revision);
    renderViolations(revision);
    renderAll();
  } catch (error) {
    const failure =
      error instanceof ApiFailure
        ? error.failure
        : { kind: "network", message: (error as Error).message };
    setPreview(failed(preview, failure, 1));
    renderParameters();
  }
}

async function bootstrap(): Promise<void> {
  viewer = createViewer(canvas);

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

  renderAll();

  try {
    const templates = await fetchTemplates();
    templatesEl.innerHTML = "";
    for (const entry of templates) {
      templatesById.set(entry.id, entry);
      const button = document.createElement("button");
      button.type = "button";
      button.className = "template";
      button.textContent = entry.name;
      const meta = document.createElement("small");
      meta.textContent = `${entry.parameters.length} 个参数 · ${entry.id}`;
      button.append(meta);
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
  get: () => ({ panel, preview, log, latest, rfq, selectedViolation }),
});
