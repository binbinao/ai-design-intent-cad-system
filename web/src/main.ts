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
  addUnmetRequirement,
  changeParameters,
  createRfq,
  editCustomer,
  fetchChanges,
  fetchRevision,
  fetchRfq,
  fetchTemplates,
  type ChangeLine,
  type ParameterSpec,
  type Revision,
  type Template,
} from "./api";
import {
  activeHighlightMaterials,
  geometryCheck,
  selectViolation,
  violationRows,
  type ViolationRow,
} from "./dfmPresentation";
import { empty, failed, startLoading, succeeded, visibleModel, type PreviewState } from "./previewState";
import { fromServer, summarise, type RfqReadModel } from "./rfqView";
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
      <h2>意图记录</h2>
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
    rfq = fromServer(await editCustomer(rfq.rfqId, fields));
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
    rfq = fromServer(await addUnmetRequirement(rfq.rfqId, { text }));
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

function describeRange(spec: ParameterSpec): string {
  if (spec.values?.length) return spec.values.join(" / ");
  if (spec.min !== undefined && spec.max !== undefined) {
    return `${spec.min}–${spec.max} ${spec.unit}`;
  }
  return spec.unit;
}

function renderParameters(): void {
  if (!template || !revision) {
    formEl.innerHTML = "";
    return;
  }

  templateNameEl.textContent = `${template.name} · 模板版本 ${template.version}`;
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
    input.value = revision.parameters[spec.name] ?? "";
    input.autocomplete = "off";
    input.spellcheck = false;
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
    setPreview(succeeded(preview, {
      revision: next.revision,
      glbUrl: next.glb_url,
      envelopeMm: next.envelope_mm,
      violations: next.violations,
    }));
    renderParameters();
    renderDetails(next);
    renderViolations(next);
    await refreshLog(next.record_id);
  } catch (error) {
    const failure = error instanceof ApiFailure
      ? error.failure
      : { kind: "network", message: (error as Error).message };
    setPreview(failed(preview, failure, revision.revision + 1));
    parameterErrorEl.hidden = false;
    parameterErrorEl.textContent = failure.message;
    // Put the field back to the value that actually exists, so the form never
    // shows a number the design does not have.
    renderParameters();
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

async function refreshLog(recordId: string): Promise<void> {
  const lines: ChangeLine[] = await fetchChanges(recordId);
  changesEl.innerHTML = "";
  for (const line of lines) {
    const item = document.createElement("li");
    item.className = "change";
    const head = document.createElement("div");
    head.className = "change-head";
    head.textContent = `#${line.sequence} · ${line.recorded_at} · ${line.source_channel}`;
    const changed = document.createElement("div");
    changed.className = "change-body";
    changed.textContent = Object.entries(line.changed)
      .map(([key, value]) => `${key} → ${value}`)
      .join(", ") || "(模板默认值)";
    const meta = document.createElement("div");
    meta.className = "change-meta";
    const mass = line.quality?.["mass_g"];
    meta.textContent = [
      `引擎 ${line.engine_version}`,
      `模板 ${line.template.version}`,
      typeof mass === "number" ? `重量 ${mass.toFixed(2)} g` : "重量不可用",
    ].join(" · ");
    item.append(head, changed, meta);
    changesEl.append(item);
  }
  changesEl.scrollTop = changesEl.scrollHeight;
}

async function openTemplate(chosen: Template): Promise<void> {
  template = chosen;
  parameterErrorEl.hidden = true;
  rfqErrorEl.hidden = true;
  formEl.innerHTML = "";
  measurementsEl.innerHTML = "";
  violationsEl.innerHTML = "";
  changesEl.innerHTML = "";
  revision = null;
  rfq = null;
  setPreview(startLoading(preview, 1));

  try {
    // Create through the container route: the RFQ is the document the user is
    // making, and its design comes out of the same call.
    const created = await createRfq(chosen.id, { name: "" });
    const r = await fetchRfq(created.rfq_id);
    rfq = fromServer(r);
    revision = await fetchRevision(r.design.read_url);
    renderRfq();
    setPreview(succeeded(preview, {
      revision: revision.revision,
      glbUrl: revision.glb_url,
      envelopeMm: revision.envelope_mm,
      violations: revision.violations,
    }));
    renderParameters();
    renderDetails(revision);
    renderViolations(revision);
    await refreshLog(revision.record_id);
  } catch (error) {
    const failure = error instanceof ApiFailure
      ? error.failure
      : { kind: "network", message: (error as Error).message };
    setPreview(failed(preview, failure, 1));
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
  get: () => ({ preview, revision, inFlight }),
});
