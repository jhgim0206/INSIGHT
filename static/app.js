"use strict";

const TAG_NAMES = {};
const PURPOSE_LABEL = { pre: "사전 진단", post: "사후 평가", practice: "동형 연습", confirm: "확인 질문", review: "복습" };
const STATE_LABEL = { none: "-", candidate: "반복 후보", confirmed: "오개념 유지", released: "해제" };
const STAGE_LABEL = ["당일", "1일 후", "3일 후", "7일 후"];
const LEVEL_LABEL = { beginner: "초급", intermediate: "중급" };

const S = {
  user: null, level: "beginner",
  mode: null, queue: [], total: 0,
  current: null, shownAt: 0, last: null,
  resume: null, // 확인 질문을 끼워 넣은 뒤 돌아갈 흐름
};

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const uuid = () => (crypto.randomUUID ? crypto.randomUUID().replace(/-/g, "") : Date.now().toString(16) + Math.random().toString(16).slice(2));

function demoNow() {
  const days = Number($("dayOffset").value || 0);
  if (!days) return null;
  return new Date(Date.now() + days * 86400000).toISOString();
}

async function api(method, path, body, params) {
  const url = new URL(path, location.origin);
  Object.entries(params || {}).forEach(([k, v]) => v != null && url.searchParams.set(k, v));
  const res = await fetch(url, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg = data.message || (Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join(", ") : "요청에 실패했습니다");
    throw new Error(msg);
  }
  return data;
}

function toast(msg) {
  const t = $("toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (t.hidden = true), 3200);
}

function showTab(name) {
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  document.querySelectorAll(".tab").forEach((s) => (s.hidden = s.id !== `tab-${name}`));
  if (name === "review") loadReview();
}

// ---------- 로그인 (ID만) ----------
$("login").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const u = await api("POST", "/users", { user_id: $("userId").value.trim(), level: $("level").value });
    S.user = u.user_id;
    S.level = u.level;
    localStorage.setItem("grammar_user", JSON.stringify(u));
    $("welcome").hidden = true;
    $("tabs").hidden = false;
    await loadTags();
    showTab("learn");
    toast(`${u.user_id} 님, ${LEVEL_LABEL[u.level]} 수준으로 시작합니다`);
  } catch (err) {
    toast(err.message);
  }
});

$("level").addEventListener("change", () => {
  if (S.user) $("login").requestSubmit();
});

async function loadTags() {
  const tags = await api("GET", "/tags");
  const sel = $("practiceTag");
  sel.innerHTML = "";
  tags.forEach((t) => {
    TAG_NAMES[t.id] = t.name;
    sel.insertAdjacentHTML("beforeend", `<option value="${esc(t.id)}">${esc(t.id)} ${esc(t.name)}</option>`);
  });
}

document.querySelectorAll("#tabs button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));

// ---------- 학습 화면 ----------
document.querySelectorAll(".mode").forEach((b) =>
  b.addEventListener("click", () => startMode(b.dataset.mode, b.dataset.mode === "practice" ? $("practiceTag").value : null))
);

async function startMode(mode, tag) {
  document.querySelectorAll(".mode").forEach((b) => b.classList.toggle("active", b.dataset.mode === mode));
  hideBanner();
  $("resultCard").hidden = true;
  try {
    const r = await api("GET", "/questions", null, { user_id: S.user, purpose: mode, tag });
    S.mode = mode;
    S.queue = mode === "practice" ? r.items.slice(0, 1) : r.items;
    S.total = S.queue.length;
    S.resume = null;
    if (!r.available) {
      if (mode === "pre" || mode === "post") return showResult(mode);
      showEmpty(`${tag} 개념의 검수된 연습 문항을 모두 풀었습니다. 복습 탭에서 일정에 맞춰 다시 확인해 보세요.`);
      return;
    }
    nextQuestion();
  } catch (err) {
    toast(err.message);
  }
}

function showEmpty(msg) {
  $("qcard").hidden = true;
  $("resultCard").hidden = true;
  $("learnEmpty").hidden = false;
  $("learnEmpty").textContent = msg;
}

function nextQuestion() {
  const q = S.queue.shift();
  if (!q) {
    if (S.resume) {
      const r = S.resume;
      S.resume = null;
      Object.assign(S, r);
      return nextQuestion();
    }
    if (S.mode === "pre" || S.mode === "post") return showResult(S.mode);
    showEmpty("연습 문제를 풀었습니다. 다른 개념을 고르거나 복습 탭으로 이동해 보세요.");
    return;
  }
  renderQuestion(q);
}

function renderQuestion(q) {
  S.current = q;
  S.shownAt = performance.now();
  $("learnEmpty").hidden = true;
  $("resultCard").hidden = true;
  $("qcard").hidden = false;
  $("qPurpose").textContent = PURPOSE_LABEL[q.purpose] || q.purpose;
  $("qTag").textContent = `${q.tag} ${TAG_NAMES[q.tag] || ""}`;
  const done = S.total - S.queue.length;
  $("qProgress").textContent = q.purpose === "pre" || q.purpose === "post" ? `${done} / ${S.total}` : "";
  $("qStem").textContent = q.stem;
  const box = $("qChoices");
  box.innerHTML = "";
  q.choices.forEach((c) => {
    const b = document.createElement("button");
    b.className = "choice";
    b.textContent = `${c.id.toUpperCase()}. ${c.text}`;
    b.dataset.id = c.id;
    b.addEventListener("click", () => submitAnswer(c.id));
    box.appendChild(b);
  });
  $("qFeedback").hidden = true;
  ["btnExplain", "btnSame", "btnNext"].forEach((id) => ($(id).hidden = true));
}

async function submitAnswer(choiceId) {
  const q = S.current;
  const buttons = [...$("qChoices").children];
  buttons.forEach((b) => (b.disabled = true));
  const purpose = q.purpose === "confirm" ? "confirm" : S.mode;
  try {
    const r = await api("POST", "/attempts", {
      user_id: S.user, question_id: q.question_id, choice_id: choiceId,
      attempt_id: uuid(), purpose, elapsed_ms: Math.round(performance.now() - S.shownAt), now: demoNow(),
    });
    S.last = r;
    buttons.forEach((b) => {
      if (b.dataset.id === r.correct_choice_id) b.classList.add("correct");
      else if (b.dataset.id === choiceId) b.classList.add("wrong");
    });
    const fb = $("qFeedback");
    fb.hidden = false;
    fb.className = "feedback " + (r.is_correct ? "ok" : "bad");
    fb.textContent = r.is_correct
      ? "정답입니다."
      : `오답입니다. 이 선택은 ‘${TAG_NAMES[r.chosen_tag] || r.chosen_tag}’ 유형의 오답이에요.` +
        (r.review && r.review.stage === 0 ? " 오늘 복습 목록에 추가했어요." : "");
    if (purpose === "confirm" && r.state_change) {
      fb.textContent += r.state_change === "released"
        ? " 확인 질문을 맞혀서 반복 후보를 해제했어요."
        : " 확인 질문도 틀려서 이 개념을 집중 복습 대상으로 유지해요.";
    }
    $("btnExplain").hidden = r.is_correct;
    $("btnSame").hidden = purpose === "pre" || purpose === "post" ? r.is_correct : false;
    $("btnNext").hidden = false;
    $("btnNext").textContent = S.queue.length || S.resume ? "다음 문제" : "마치기";
    if (r.repeat_candidate && r.confirm_available && purpose !== "confirm") {
      showBanner(`‘${TAG_NAMES[r.question_tag]}’ 개념을 서로 다른 문제에서 ${r.tag_state.wrong_count}번 틀렸어요. 반복 오답인지 확인 질문으로 점검해 볼까요?`,
        "확인 질문 풀기", () => startConfirm(r.question_tag));
    }
  } catch (err) {
    buttons.forEach((b) => (b.disabled = false));
    toast(err.message);
  }
}

function showBanner(text, btnLabel, onClick, cls = "") {
  const b = $("banner");
  b.className = "banner " + cls;
  b.innerHTML = `<span>${esc(text)}</span>`;
  if (btnLabel) {
    const btn = document.createElement("button");
    btn.textContent = btnLabel;
    btn.addEventListener("click", onClick);
    b.appendChild(btn);
  }
  b.hidden = false;
}
function hideBanner() { $("banner").hidden = true; }

async function startConfirm(tag) {
  hideBanner();
  try {
    const r = await api("GET", "/questions", null, { user_id: S.user, purpose: "confirm", tag });
    if (!r.available) return toast("확인 질문이 더 없습니다");
    S.resume = { mode: S.mode, queue: S.queue, total: S.total };
    S.queue = [];
    renderQuestion(r.items[0]);
  } catch (err) {
    toast(err.message);
  }
}

$("btnNext").addEventListener("click", nextQuestion);
$("btnSame").addEventListener("click", async () => {
  const tag = S.current.tag;
  try {
    const r = await api("GET", "/questions", null, { user_id: S.user, purpose: "practice", tag });
    if (!r.available) return toast("이 개념의 검수된 연습 문항을 모두 풀었습니다. 복습 일정에서 다시 만나요.");
    if (S.mode !== "practice") S.resume = S.resume || { mode: S.mode, queue: S.queue, total: S.total };
    S.mode = "practice";
    S.queue = [];
    S.total = 1;
    $("practiceTag").value = tag;
    renderQuestion(r.items[0]);
  } catch (err) {
    toast(err.message);
  }
});
$("btnExplain").addEventListener("click", () => askExplain({ attempt_id: S.last.attempt_id }, S.current));

// ---------- 사전 진단·사후 평가 완료 화면 ----------
function fmtPct(v, suffix = "%") {
  if (v == null) return "-";
  return (Number.isInteger(v) ? v : v.toFixed(1)) + suffix;
}
const NOT_EVAL = "미평가";
function fmtRate(a) {
  return a.answered ? fmtPct(a.rate) : NOT_EVAL;
}
function fmtCount(a) {
  if (!a.answered) return NOT_EVAL;
  return `${a.correct}/${a.answered}문항${a.complete ? "" : ` · ${a.answered}/${a.total} 진행 중`}`;
}
function fmtDiff(v) {
  if (v == null) return NOT_EVAL;
  return (v > 0 ? "+" : "") + fmtPct(v, "%p");
}
function diffClass(v) {
  return v == null || v === 0 ? "flat" : v > 0 ? "up" : "down";
}
function tagLabel(id, name) {
  return `${esc(id)} ${esc(name || TAG_NAMES[id] || "")}`;
}

async function showResult(purpose) {
  hideBanner();
  $("qcard").hidden = true;
  $("learnEmpty").hidden = true;
  const box = $("resultCard");
  try {
    const r = await api("GET", `/users/${encodeURIComponent(S.user)}/assessment`, null, { purpose });
    box.innerHTML = renderResult(r);
    box.hidden = false;
    const go = $("resultGo");
    if (go) go.addEventListener("click", () => showTab("review"));
    const next = $("resultNext");
    if (next) next.addEventListener("click", () => startMode("post"));
    box.scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (err) {
    toast(err.message);
  }
}

function renderResult(r) {
  const isPost = r.purpose === "post";
  const title = isPost ? "사후 평가 완료!" : "사전 진단 완료!";
  const sub = isPost ? "학습 전후의 문법 이해도를 확인하세요." : "현재 나의 문법 이해도를 확인하세요.";
  const pre = r.pre, post = r.post;
  const iq = r.improved_questions;
  const iqText = iq == null ? "사전·사후 평가 완료 후 계산"
    : iq > 0 ? `${iq}문항 향상` : iq < 0 ? `${-iq}문항 하락` : "변화 없음";
  const bar = (label, a, cls) => {
    const h = a.rate == null ? 0 : a.rate;
    return `<div class="vbar-col">
      <div class="vbar-area"><div class="vbar ${cls}" style="height:${h}%">
        <span class="vbar-val ${cls}${a.answered ? "" : " none"}">${fmtRate(a)}</span></div></div>
      <div class="vbar-label">${label}</div></div>`;
  };
  const rows = r.tags.map((t) => `<tr><td>${tagLabel(t.tag, t.name)}</td>
      <td class="${t.pre.answered ? "" : "none"}">${fmtRate(t.pre)}</td><td class="${t.post.answered ? "" : "none"}">${fmtRate(t.post)}</td>
      <td class="delta ${diffClass(t.diff)}">${fmtDiff(t.diff)}</td></tr>`).join("");
  let weak;
  if (r.remaining_weak.length) {
    const scheduled = r.remaining_weak.some((w) => w.review_scheduled);
    weak = `<div class="weak-box"><b>추가 학습이 필요한 개념</b>
      ${r.remaining_weak.map((w) => `<div class="weak-name">${esc(w.name)} <span class="muted small">(${esc(w.tag)} · 정답률 ${fmtPct(w.rate)})</span></div>`).join("")}
      <p class="muted small">${scheduled ? "해당 개념의 복습 일정이 등록되었습니다." : "복습·기록 탭에서 같은 개념의 문항으로 다시 확인해 보세요."}</p></div>`;
  } else {
    weak = `<div class="weak-box ok"><b>추가 학습이 필요한 개념</b><p class="small">이번 ${isPost ? "사후 평가" : "사전 진단"}에서 틀린 개념이 없어요.</p></div>`;
  }
  return `
    <div class="result-head">
      <div class="check">✓</div>
      <h2>${title}</h2>
      <p class="muted small">${sub}</p>
      <div class="score">${fmtPct(r.score, "점")}</div>
      <b>${r.answered}문항 중 ${r.correct}문항 정답</b>
    </div>
    <div class="stat-grid three">
      <div class="stat center"><div class="stat-label">사전 진단</div><div class="stat-value sm ${pre.answered ? "" : "none"}">${fmtRate(pre)}</div><div class="stat-sub">${fmtCount(pre)}</div></div>
      <div class="stat center"><div class="stat-label">사후 평가</div><div class="stat-value sm ${post.answered ? "blue" : "none"}">${fmtRate(post)}</div><div class="stat-sub">${fmtCount(post)}</div></div>
      <div class="stat center"><div class="stat-label">개선 정도</div><div class="stat-value sm ${r.improvement == null ? "none" : diffClass(r.improvement)}">${fmtDiff(r.improvement)}</div><div class="stat-sub">${iqText}</div></div>
    </div>
    <h3>사전·사후 정답률 비교</h3>
    <div class="vchart">
      <div class="vaxis">${[100, 75, 50, 25, 0].map((v) => `<span style="bottom:${v}%">${v}%</span>`).join("")}</div>
      <div class="vplot">
        ${[100, 75, 50, 25].map((v) => `<div class="gridline" style="bottom:${v}%"></div>`).join("")}
        ${bar("사전 진단", pre, "pre")}${bar("사후 평가", post, "post")}
      </div>
    </div>
    <h3>문법 개념별 개선 결과</h3>
    <table class="grid result-table"><thead><tr><th>문법 개념</th><th>사전</th><th>사후</th><th>변화</th></tr></thead>
      <tbody>${rows}</tbody></table>
    ${weak}
    ${isPost ? "" : (r.post.complete ? "" : `<button id="resultNext" class="secondary wide">사후 평가 시작하기</button>`)}
    <button id="resultGo" class="wide">복습 일정 확인하기</button>`;
}

// ---------- 설명 화면 ----------
async function askExplain(payload, question) {
  showTab("explain");
  const box = $("explainBox");
  box.innerHTML = `<p class="muted">검수 자료에서 근거를 찾고 설명을 확인하는 중입니다…</p>`;
  try {
    const r = await api("POST", "/ask", { user_id: S.user, level: S.level, ...payload });
    renderExplain(r, question, payload.question);
  } catch (err) {
    box.innerHTML = `<span class="status error">오류</span><p>${esc(err.message)}</p>`;
  }
}

const REASON_TEXT = {
  no_evidence: "검수된 문법 자료에서 이 질문의 근거를 찾지 못했어요.",
  llm_unavailable: "AI 해설 기능이 연결되어 있지 않아요(API 키 미설정). 아래 근거 자료를 먼저 확인해 주세요.",
  model_reported_insufficient: "근거 자료만으로는 확실한 설명을 만들 수 없었어요.",
  no_citation: "설명에 근거 인용이 없어 보류했어요.",
};
function reasonText(reason) {
  if (!reason) return "";
  if (REASON_TEXT[reason]) return REASON_TEXT[reason];
  if (reason.startsWith("quote_mismatch") || reason.startsWith("unknown_source")) return "설명이 인용한 문장이 원문과 일치하지 않아 보류했어요.";
  if (reason.startsWith("semantic_mismatch")) return "설명 내용이 근거와 맞지 않을 수 있어 보류했어요.";
  if (reason.startsWith("api_error")) return "AI 서비스 응답에 실패했어요. 풀이 기록과 복습 일정은 그대로 저장되어 있어요.";
  return reason;
}

function renderExplain(r, question, freeText) {
  const box = $("explainBox");
  const label = { ok: "근거 확인됨", needs_review: "설명 보류 (needs_review)", error: "오류" }[r.status] || r.status;
  let html = `<div class="section-head"><span class="status ${esc(r.status)}">${esc(label)}</span>
    <span class="muted small">${esc(LEVEL_LABEL[r.level])} 설명${r.cached ? " · 저장된 해설" : ""}</span></div>`;
  if (question) {
    html += `<p class="muted">문항: ${esc(question.stem)}</p>`;
  } else if (freeText) {
    html += `<p class="muted">질문: ${esc(freeText)}</p>`;
  }
  if (r.status === "ok") {
    html += `<p class="explain-text">${esc(r.explanation)}</p>`;
    if (r.example) html += `<div class="example"><b>예문</b> ${esc(r.example)}</div>`;
    html += `<div class="sources"><b>출처</b>${r.citations.map((c) =>
      `<div class="source">[${esc(c.doc_id)}] ${esc(c.title)} — <q>${esc(c.quote)}</q></div>`).join("")}</div>`;
  } else {
    html += `<p>${esc(reasonText(r.reason))}</p>`;
    if (r.evidence && r.evidence.length) {
      html += `<div class="sources"><b>관련 검수 자료</b>${r.evidence.map((e) =>
        `<div class="source">[${esc(e.doc_id)}] ${esc(e.title)}</div>`).join("")}</div>`;
    }
  }
  if (question && question.tag) {
    html += `<div class="actions"><button id="explainSame">같은 개념 다른 문제로 확인하기</button></div>`;
  }
  box.innerHTML = html;
  const btn = $("explainSame");
  if (btn) btn.addEventListener("click", () => { showTab("learn"); $("btnSame").click(); });
}

$("freeAsk").addEventListener("submit", (e) => {
  e.preventDefault();
  const q = $("freeQ").value.trim();
  if (q) askExplain({ question: q }, null);
});

// ---------- 복습·기록 화면 ----------
async function loadReview() {
  if (!S.user) return;
  try {
    const now = demoNow();
    const [rv, sm, db] = await Promise.all([
      api("GET", "/reviews", null, { user_id: S.user, now }),
      api("GET", `/users/${encodeURIComponent(S.user)}/summary`, null, { now }),
      api("GET", `/users/${encodeURIComponent(S.user)}/dashboard`, null, { now }),
    ]);
    renderDashboard(db);
    renderReviews(rv);
    renderSummary(sm);
  } catch (err) {
    toast(err.message);
  }
}

function renderDashboard(d) {
  $("dTotal").textContent = `${d.total_attempts}문항`;
  $("dAcc").textContent = fmtPct(d.accuracy);
  $("dAccSub").textContent = `${d.correct} / ${d.total_attempts}문항`;
  $("dWeak").textContent = `${d.weak_tags.length}개`;
  $("dTime").textContent = d.avg_seconds == null ? "-" : `${d.avg_seconds}초`;
  const line = (a, cls) => `<div class="hbar"><div class="track"><div class="fill ${cls}" style="width:${a.rate || 0}%"></div></div>
      <span class="hval${a.answered ? "" : " none"}">${fmtRate(a)}</span></div>`;
  $("dBars").innerHTML = d.tag_compare.map((t) => `<div class="tag-bars">
      <div class="tag-name">${tagLabel(t.tag, t.name)}</div>${line(t.pre, "pre")}${line(t.post, "post")}</div>`).join("");
  const tr = d.today_review;
  $("dTodayRate").textContent = tr.target ? fmtPct(tr.rate) : "-";
  $("dTodayCount").textContent = tr.target ? `${tr.done} / ${tr.target}문항 완료` : "";
  $("dTodayFill").style.width = `${tr.rate || 0}%`;
  $("dTodayLeft").textContent = tr.target ? `남은 복습 문항: ${tr.remaining}문항` : "오늘 예정된 복습이 없어요.";
  $("dWeakList").innerHTML = d.weak_tags.length
    ? d.weak_tags.map((w) => `<div class="weak-row"><span>${tagLabel(w.tag, w.name)}</span>
        <span class="warn-text">반복 오답 ${w.wrong_count}회</span></div>`).join("")
    : `<p class="muted small">아직 집중 학습이 필요한 개념이 없어요.</p>`;
}

function fmtDate(s) {
  if (!s) return "-";
  const d = new Date(s);
  return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

function renderReviews(rv) {
  $("reviewNow").textContent = `기준 시각 ${fmtDate(rv.now)}${rv.due_total > rv.due.length ? ` · 도래 ${rv.due_total}건 중 ${rv.due.length}건` : ""}`;
  const list = $("reviewList");
  list.innerHTML = "";
  if (!rv.due.length) {
    list.innerHTML = `<p class="muted">${esc(rv.message)}${rv.upcoming.length ? ` 다음 복습: ${rv.upcoming.map((u) => `${esc(u.tag)} ${fmtDate(u.due_at)}`).join(", ")}` : ""}</p>`;
    return;
  }
  rv.due.forEach((it) => {
    const el = document.createElement("div");
    el.className = "review-item";
    if (!it.question) {
      el.innerHTML = `<b>${esc(it.tag)}</b> <span class="muted">복습할 문항이 없습니다</span>`;
      list.appendChild(el);
      return;
    }
    el.innerHTML = `<div class="q-meta"><span class="pill tag">${esc(it.tag)} ${esc(TAG_NAMES[it.tag] || "")}</span>
      <span class="pill">${esc(STAGE_LABEL[it.stage] || it.stage)} 복습</span>
      ${it.reused ? '<span class="pill" title="신규 평가로 집계하지 않음">다시 풀기</span>' : ""}</div>
      <p class="stem">${esc(it.question.stem)}</p><div class="choices"></div><div class="feedback" hidden></div>`;
    const box = el.querySelector(".choices");
    const shownAt = performance.now();
    it.question.choices.forEach((c) => {
      const b = document.createElement("button");
      b.className = "choice";
      b.textContent = c.text;
      b.dataset.id = c.id;
      b.addEventListener("click", async () => {
        [...box.children].forEach((x) => (x.disabled = true));
        try {
          const r = await api("POST", "/attempts", {
            user_id: S.user, question_id: it.question.question_id, choice_id: c.id,
            attempt_id: uuid(), purpose: "review", elapsed_ms: Math.round(performance.now() - shownAt), now: demoNow(),
          });
          [...box.children].forEach((x) => {
            if (x.dataset.id === r.correct_choice_id) x.classList.add("correct");
            else if (x.dataset.id === c.id) x.classList.add("wrong");
          });
          const fb = el.querySelector(".feedback");
          fb.hidden = false;
          fb.className = "feedback " + (r.is_correct ? "ok" : "bad");
          const rvw = r.review;
          fb.textContent = r.is_correct
            ? (rvw && rvw.status === "done" ? "정답! 이 개념의 복습을 모두 마쳤어요." : `정답! 다음 복습은 ${fmtDate(rvw && rvw.due_at)}이에요.`)
            : "오답이에요. 오늘 다시 복습하도록 일정을 되돌렸어요.";
          setTimeout(loadReview, 1800);
        } catch (err) {
          [...box.children].forEach((x) => (x.disabled = false));
          toast(err.message);
        }
      });
      box.appendChild(b);
    });
    list.appendChild(el);
  });
}

function pct(a) {
  return a.answered ? `${a.correct}/${a.answered}` : "-";
}

function renderSummary(sm) {
  $("tagTable").querySelector("tbody").innerHTML = sm.tags.map((t) => `
    <tr><td>${esc(t.id)} ${esc(t.name)}</td>
    <td class="state-${esc(t.state)}">${esc(STATE_LABEL[t.state] || t.state)}</td>
    <td>${t.wrong_count}</td>
    <td>${pct(t.accuracy.pre)}</td><td>${pct(t.accuracy.post)}</td>
    <td>${t.review ? esc(STAGE_LABEL[t.review.stage] || t.review.stage) : "-"}</td>
    <td>${t.review ? fmtDate(t.review.due_at) : "-"}</td></tr>`).join("");
  $("historyTable").querySelector("tbody").innerHTML = sm.recent_attempts.map((a) => `
    <tr><td>${fmtDate(a.created_at)}</td><td>${esc(a.question_id)}</td>
    <td>${esc(PURPOSE_LABEL[a.purpose] || a.purpose)}${a.reused ? " (재사용)" : ""}</td>
    <td>${a.is_correct ? "정답" : "오답"}</td><td>${esc(a.choice_tag || "-")}</td>
    <td>${a.elapsed_ms != null ? (a.elapsed_ms / 1000).toFixed(1) + "초" : "-"}</td></tr>`).join("")
    || `<tr><td colspan="6" class="muted">아직 기록이 없습니다</td></tr>`;
}

$("dayOffset").addEventListener("change", () => {
  if (!$("tab-review").hidden) loadReview();
  toast(Number($("dayOffset").value) ? `시연 모드: 오늘 + ${$("dayOffset").value}일 기준으로 기록합니다` : "실제 현재 시각으로 기록합니다");
});

// 이전 ID 자동 입력
try {
  const saved = JSON.parse(localStorage.getItem("grammar_user") || "null");
  if (saved) {
    $("userId").value = saved.user_id;
    $("level").value = saved.level;
  }
} catch (_) { /* 무시 */ }
