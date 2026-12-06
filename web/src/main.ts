/**
 * The page: template picker, parameter panel, preview, DFM panel, change log.
 *
 * The structure exists to make this ticket's rules visible:
 *
 *  - the parameter panel lists *every* parameter the template declares, each
 *    with its label, meaning, type, legal range and unit, and each one is
 *    editable;
 *  - a row's input shows the recorded value plus the user's draft beside it, so
 *    a number on screen is never a number the design does not have;
 *  - a refusal (from the panel's own check or from the server) names the legal
 *    range and puts the field back to what exists;
 *  - when the other channel (NL) wrote first, the later write still wins and the
 *    notice says which change it overrode and that both are in the log.
 *
 * Everything decided here is formatting and wiring; the decisions themselves are
 * in `parameterPanel.ts` / `changeLog.ts` / `previewState.ts`, which are the only
 * places with tests.
 */

import {
  ApiFailure,
  changeParameters,
  createRecord,
  fetchChanges,
  fetchTemplates,
  type Revision,
} from "./api";
import { changeLines, emptyLog, received, type LogState } from "./changeLog";
import {
  acknowledgeConflict,
  applied,
  beginEdit,
  conflictNotice,
  emptyPanel,
  isSending,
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
import { createViewer, type Viewer } from "./viewer";

const root = document.querySelector<HTMLDivElement>("#app");
if (!root) throw new Error("#app missing");

root.innerHTML = `
  <header class="bar">
    <h1>概念模型</h1>
    <p class="sub">参数与自然语言改的是同一份意图记录;改完服务端立刻重新推导几何。</p>
  </header>

  <main class="layout">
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
const changesEl = must<HTMLOListElement>("#changes");
const canvas = must<HTMLCanvasElement>("#canvas");

let viewer: Viewer | null = null;
let panel: PanelState = emptyPanel();
let preview: PreviewState = empty();
let log: LogState = emptyLog();
/** The last server payload, kept for the numbers that are not parameters. */
let latest: Revision | null = null;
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
  renderParameters();
  renderConflict();
  renderLog();
}

function setPreview(next: PreviewState): void {
  preview = next;
  renderPreview();
}

function renderPreview(): void {
  const url = visibleModel(preview);

  if (preview.status === "loading") {
    previewStatusEl.textContent = "推导中…";
    previewStatusEl.dataset.tone = "loading";
    overlayEl.hidden = false;
    overlayEl.className = "overlay";
    overlayEl.textContent = "正在重新推导几何…";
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

  if (!viewer) return;
  if (url) void viewer.show(url).catch((error: unknown) => {
    setPreview(failed(preview, { kind: "render", message: (error as Error).message }));
  });
  else viewer.clear();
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
    select.addEventListener("change", () => commit(row.name, select.value));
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
    input.addEventListener("input", () => {
      panel = beginEdit(panel, row.name, input.value);
      // Only the refusal for this row can have changed.
      renderParameters();
      const next = document.querySelector<HTMLInputElement>(`#${inputId}`);
      if (next) {
        next.focus();
        next.setSelectionRange(next.value.length, next.value.length);
      }
    });
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        commit(row.name, input.value);
      }
      if (event.key === "Escape") {
        panel = beginEdit(panel, row.name, row.value);
        renderParameters();
      }
    });
    input.addEventListener("blur", () => {
      if (!panel.drafts[row.name]) return;
      commit(row.name, input.value);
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
        .map(([name, value]) => `${name} → ${value}`)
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

// -- actions --------------------------------------------------------------

async function commit(name: string, value: string): Promise<void> {
  // The panel re-renders on every keystroke, which blurs the input, which is a
  // commit.  `shouldSend` is what keeps one edit from reaching the record twice
  // (and from appending a change nobody made).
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
  if (isSending(panel)) {
    // A build for this revision is already in flight; the queued call will run
    // after it, so this one has nothing to add.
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
      }),
    );
    renderDetails(updated);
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

async function openTemplate(chosen: Template): Promise<void> {
  panel = emptyPanel();
  log = emptyLog();
  latest = null;
  measurementsEl.innerHTML = "";
  renderAll();
  setPreview(startLoading(preview, 1));

  try {
    const created = await createRecord(chosen.id);
    latest = created;
    panel = opened(panel, chosen, created);
    log = received(log, await fetchChanges(created.record_id));
    setPreview(
      succeeded(preview, {
        revision: created.revision,
        glbUrl: created.glb_url,
        envelopeMm: created.envelope_mm,
      }),
    );
    renderDetails(created);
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
  renderAll();

  try {
    const templates = await fetchTemplates();
    templatesEl.innerHTML = "";
    for (const entry of templates) {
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
Object.defineProperty(window, "__aidc", {
  get: () => ({ panel, preview, log, latest }),
});
