import { ask, getRepoAccess, getSyncState } from "./assistant-core.mjs";
import { demoPersonas, demoRepo, DEMO_NOTICE } from "./mock-data.mjs";

const QUICK_QUESTIONS = {
  visitor: ["你是谁？", "怎么联系你？", "这个仓库最近改了什么？"],
  wangmin: ["最近改了什么？", "怎么开始接入这个仓库？", "有哪些安全相关的变更？"],
  lijiang: ["最近改了什么？", "这个仓库的 README 说了什么？"],
};

const GREETINGS = {
  visitor:
    "你好，我是演示助理。你可以了解公开资料；仓库内容仅对授权成员开放。",
  wangmin:
    "你好，王敏。你已被演示数据授权为试点仓库管理员，可以只读查询 README、CHANGELOG、Release 与已合并 PR。",
  lijiang:
    "你好，李强。演示数据中没有你在试点仓库的授权记录，仓库相关问题会被拒绝。",
};

const state = {
  personaKey: "visitor",
  simulateSyncFailure: false,
  messages: [],
};

const els = {
  personaBar: document.getElementById("personaBar"),
  messages: document.getElementById("messages"),
  quick: document.getElementById("quick"),
  form: document.getElementById("askForm"),
  input: document.getElementById("question"),
  accessBody: document.getElementById("accessBody"),
  syncBody: document.getElementById("syncBody"),
  evidenceBody: document.getElementById("evidenceBody"),
  staleToggle: document.getElementById("staleToggle"),
  banner: document.getElementById("demoBanner"),
};

const persona = () =>
  demoPersonas.find((item) => item.key === state.personaKey) || demoPersonas[0];

function formatUtc(iso) {
  if (!iso) return "—";
  return `${new Date(iso).toISOString().slice(0, 16).replace("T", " ")} UTC`;
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function renderPersonas() {
  els.personaBar.replaceChildren();
  for (const item of demoPersonas) {
    const button = element("button", "persona");
    button.type = "button";
    button.textContent = item.label;
    button.setAttribute("role", "tab");
    button.setAttribute("aria-selected", String(item.key === state.personaKey));
    button.addEventListener("click", () => switchPersona(item.key));
    els.personaBar.append(button);
  }
}

function renderQuickQuestions() {
  els.quick.replaceChildren();
  for (const question of QUICK_QUESTIONS[state.personaKey] || []) {
    const button = element("button", "quick-item", question);
    button.type = "button";
    button.addEventListener("click", () => submitQuestion(question));
    els.quick.append(button);
  }
}

function switchPersona(key) {
  if (key === state.personaKey) return;
  state.personaKey = key;
  state.messages = [];
  renderPersonas();
  renderQuickQuestions();
  renderMessages();
  renderSidePanels();
  addAssistantMessage({
    kind: "greeting",
    answer: GREETINGS[key],
    citations: [],
    access: getRepoAccess(demoRepo, persona()),
    sync: { lastSyncedAt: null, stale: false, warning: null },
  });
}

function renderAccessCard() {
  const access = getRepoAccess(demoRepo, persona());
  els.accessBody.replaceChildren();

  const publicRow = element("div", "access-row");
  publicRow.append(
    element("span", "access-label", "公开资料访问"),
    element("span", "pill pill-allow", "允许")
  );
  const publicNote = element(
    "p",
    "muted",
    "公开资料：仅包含本人批准公开的简介、擅长方向与联系方式。"
  );

  const repoRow = element("div", "access-row");
  repoRow.append(
    element("span", "access-label", "仓库访问"),
    element(
      "span",
      access.allowed ? "pill pill-allow" : "pill pill-deny",
      access.allowed ? "允许" : "拒绝"
    )
  );
  const repoNote = element(
    "p",
    "muted",
    access.allowed
      ? `${access.message} 范围：README / CHANGELOG / Release / 默认分支提交 / 已合并 PR。`
      : access.message
  );

  els.accessBody.append(publicRow, publicNote, repoRow, repoNote);
}

function renderSyncCard() {
  const access = getRepoAccess(demoRepo, persona());
  const toggleRow = els.staleToggle.closest(".toggle");
  els.syncBody.replaceChildren();
  if (!access.allowed) {
    if (toggleRow) toggleRow.style.display = "none";
    els.syncBody.append(
      element("p", "pill pill-deny", "无仓库访问权限"),
      element(
        "p",
        "muted",
        "同步时间、同步状态与默认分支提交只对授权成员可见。"
      )
    );
    return;
  }
  if (toggleRow) toggleRow.style.display = "";
  const sync = getSyncState(demoRepo, {
    simulateSyncFailure: state.simulateSyncFailure,
  });
  els.syncBody.append(
    element("p", "muted", `最近成功同步：${formatUtc(sync.lastSyncedAt)}`),
    element(
      "p",
      sync.stale ? "pill pill-warn" : "pill pill-allow",
      sync.stale ? "数据可能过期" : "同步正常"
    )
  );
  if (sync.warning) els.syncBody.append(element("p", "warning", sync.warning));
}

function renderEvidence(result) {
  els.evidenceBody.replaceChildren();
  if (!result) {
    els.evidenceBody.append(
      element("p", "muted", "发送问题后，这里会列出引用来源与访问结论。")
    );
    return;
  }
  if (result.kind === "greeting") {
    els.evidenceBody.append(
      element("p", "muted", "演示问候，尚未查询任何仓库数据。")
    );
    return;
  }
  const meta = element("p", "muted");
  const publicLabel = result.publicAccess
    ? `公开资料访问：${result.publicAccess.allowed ? "允许" : "拒绝"}`
    : null;
  const repoLabel = `仓库访问：${result.access.allowed ? "允许" : "拒绝"}（${
    result.access.permission
  }）`;
  meta.textContent = [
    publicLabel,
    repoLabel,
    `意图：${result.intent}`,
  ]
    .filter(Boolean)
    .join(" · ");
  els.evidenceBody.append(meta);

  if (result.sync.lastSyncedAt) {
    els.evidenceBody.append(
      element(
        "p",
        "muted",
        `同步时间：${formatUtc(result.sync.lastSyncedAt)}${
          result.sync.stale ? "（可能过期）" : ""
        }`
      )
    );
  }

  if (!result.citations.length) {
    els.evidenceBody.append(
      element(
        "p",
        "muted",
        result.kind === "refusal"
          ? "无引用：拒绝访问时不返回仓库内容。"
          : "无引用来源。"
      )
    );
    return;
  }

  const list = element("ul", "citations");
  for (const citation of result.citations) {
    const li = element("li");
    const link = element("a", null, citation.title);
    link.href = citation.url;
    link.target = "_blank";
    link.rel = "noreferrer noopener";
    li.append(link, element("span", "ref", ` ${citation.kind} · ${citation.ref}`));
    list.append(li);
  }
  els.evidenceBody.append(list);
}

function renderSidePanels() {
  renderAccessCard();
  renderSyncCard();
  renderEvidence(state.lastResult);
}

function addUserMessage(text) {
  state.messages.push({ role: "user", text });
  renderMessages();
}

function addAssistantMessage(result) {
  state.lastResult = result;
  state.messages.push({ role: "assistant", result });
  renderMessages();
  renderEvidence(result);
}

function renderMessages() {
  els.messages.replaceChildren();
  for (const message of state.messages) {
    if (message.role === "user") {
      els.messages.append(
        element("div", "bubble user", message.text)
      );
      continue;
    }
    const wrap = element("div", "bubble assistant");
    const lines = String(message.result.answer || "").split("\n");
    let list = null;
    for (const line of lines) {
      if (line.startsWith("- ")) {
        if (!list) {
          list = element("ul", "answer-list");
          wrap.append(list);
        }
        list.append(element("li", null, line.slice(2)));
        continue;
      }
      list = null;
      if (line.trim()) wrap.append(element("p", null, line));
    }
    if (message.result.citations?.length) {
      const cites = element(
        "p",
        "cite-line",
        `引用 ${message.result.citations.length} 条，详见右侧「引用与证据」。`
      );
      wrap.append(cites);
    }
    wrap.append(element("p", "demo-foot", DEMO_NOTICE));
    els.messages.append(wrap);
  }
  els.messages.scrollTop = els.messages.scrollHeight;
}

function submitQuestion(question) {
  const text = String(question || "").trim();
  if (!text) return;
  addUserMessage(text);
  const result = ask({
    question: text,
    persona: persona(),
    repo: demoRepo,
    simulateSyncFailure: state.simulateSyncFailure,
  });
  addAssistantMessage(result);
}

function init() {
  if (els.banner) els.banner.textContent = "演示数据 · DEMO";
  renderPersonas();
  renderQuickQuestions();
  renderSidePanels();
  addAssistantMessage({
    kind: "greeting",
    answer: GREETINGS[state.personaKey],
    citations: [],
    access: getRepoAccess(demoRepo, persona()),
    sync: { lastSyncedAt: null, stale: false, warning: null },
  });

  els.form.addEventListener("submit", (event) => {
    event.preventDefault();
    const value = els.input.value;
    els.input.value = "";
    submitQuestion(value);
  });

  els.staleToggle.addEventListener("change", () => {
    state.simulateSyncFailure = els.staleToggle.checked;
    renderSyncCard();
    renderEvidence(state.lastResult);
  });

  const params = new URLSearchParams(window.location.search);
  const presetPersona = params.get("persona");
  if (
    presetPersona &&
    presetPersona !== state.personaKey &&
    demoPersonas.some((item) => item.key === presetPersona)
  ) {
    switchPersona(presetPersona);
  }
  const presetQuestion = params.get("q");
  if (presetQuestion) submitQuestion(presetQuestion);
}

init();
