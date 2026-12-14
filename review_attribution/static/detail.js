const reviewId = window.REVIEW_ID;
const $ = (id) => document.getElementById(id);

function esc(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

const aspectLabel = (review, id) => {
  const row = review.hard_facts.aspects.find((item) => item.aspect_id === id);
  return row ? row.label : id;
};

let current = null;

function render(review) {
  current = review;
  const counts = review.hard_facts.counts;
  const ratings = review.hard_facts.ratings;
  $("detail-title").textContent = review.title;
  $("detail-sub").textContent = `${review.case_id} · ${review.review_id}`;
  $("m-counts").textContent = `${counts.valid} / ${counts.negatives}`;
  $("m-ratings").textContent = `${ratings.negative_rate_pct}% · ${ratings.avg ?? "—"}`;
  $("m-systemic").textContent = String(counts.systemic);
  const tools = review.plan_summary ? review.plan_summary.tools : [];
  $("m-tools").textContent = tools.length ? tools.join(" → ") : "无规划";
  $("status-badge").textContent = review.status;
  $("summary").textContent = review.model_output.summary;
  $("export-card").href = `/reviews/${encodeURIComponent(review.review_id)}/card`;

  $("plan-trace").innerHTML = review.plan
    ? review.plan
        .map(
          (step) => `<li><b>${esc(step.action)}</b> ${esc(step.tool || "收口")} · ${esc(
            step.reason,
          )}${step.ok ? "" : ` <span class="tag high">失败 ${esc(step.error)}</span>`}</li>`,
        )
        .join("")
    : "<li>本复核未记录规划轨迹</li>";

  $("attributions").innerHTML = review.model_output.attributions
    .map(
      (item) => `<div class="attr">
        <div class="head"><b>${esc(aspectLabel(review, item.aspect_id))}</b>
        <span class="tag ${item.level === "高" ? "high" : ""}">${esc(item.level)}</span></div>
        <p>${esc(item.root_cause)}</p>
        <p class="muted">${esc(item.evidence_note)}</p>
      </div>`,
    )
    .join("");

  $("quotes").innerHTML = review.model_output.quotes
    .map(
      (item) => `<div class="quote">
        <div class="head"><b>${esc(item.review_id)}</b>
        <span class="tag">${esc(aspectLabel(review, item.aspect_id))}</span></div>
        <p class="said">“${esc(item.text)}”</p>
        <p class="muted">${esc(item.why)}</p>
      </div>`,
    )
    .join("");

  $("actions").innerHTML = review.model_output.actions
    .map(
      (item) => `<div class="action">
        <div class="head"><b>${esc(aspectLabel(review, item.aspect_id))}</b>
        <span class="tag ${item.priority === "P0" ? "p0" : ""}">${esc(item.priority)}</span>
        <span class="tag">${esc(item.owner)}</span></div>
        <p>${esc(item.task)}</p>
        <p class="muted">验收：${esc(item.success_check)}</p>
      </div>`,
    )
    .join("");

  $("digests").innerHTML = [
    ["input", review.input_sha256],
    ["hard_facts", review.hard_facts_sha256],
    ["original_output", review.original_output_sha256],
    ["edited_output", review.edited_output_sha256],
    ["final", review.final_sha256],
    ["编辑", `${(review.edit_log || []).length} 处 actions 变更`],
    ["review_id", review.review_id],
  ]
    .map(([key, value]) => `<dt>${esc(key)}</dt><dd>${esc(value)}</dd>`)
    .join("");
}

async function load() {
  try {
    const response = await fetch(`/reviews/${encodeURIComponent(reviewId)}`);
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "读取失败");
    render(data);
  } catch (error) {
    $("detail-error").textContent = error.message;
    $("detail-error").classList.remove("hidden");
  }
}

async function confirmReview() {
  const box = $("detail-error");
  box.classList.add("hidden");
  try {
    const response = await fetch(`/reviews/${encodeURIComponent(current.review_id)}/confirm`, {
      method: "POST",
    });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "确认失败");
    $("status-badge").textContent = data.status;
    $("confirm-review").disabled = true;
  } catch (error) {
    box.textContent = error.message;
    box.classList.remove("hidden");
  }
}

$("confirm-review").addEventListener("click", confirmReview);
load();
