const $ = (id) => document.getElementById(id);

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function showError(message) {
  const box = $("error-box");
  box.textContent = message;
  box.classList.remove("hidden");
}

function clearError() {
  $("error-box").classList.add("hidden");
  $("error-box").textContent = "";
}

async function loadSample() {
  clearError();
  $("run-status").textContent = "载入样例中…";
  try {
    const response = await fetch("/sample");
    const data = await response.json();
    $("case-json").value = JSON.stringify(data, null, 2);
    $("run-status").textContent = `已载入 ${data.facts.reviews.length} 条评论`;
  } catch (error) {
    showError(`样例载入失败：${error.message}`);
  }
}

async function runAgent() {
  clearError();
  let payload;
  try {
    payload = JSON.parse($("case-json").value);
  } catch (error) {
    showError(`JSON 解析失败：${error.message}`);
    return;
  }
  $("run-status").textContent = "模型查证据、跑门禁中…";
  $("run-agent").disabled = true;
  try {
    const response = await fetch("/agent/reviews", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) {
      const detail = data.detail;
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    const reviewId = data.review_id;
    const counts = data.plan_summary;
    $("result-badge").textContent = "已生成";
    $("result-badge").className = "pill";
    $("review-result").className = "result";
    $("review-result").innerHTML = `
      <h3>${escapeHtml(reviewId)}</h3>
      <p>规划 ${counts.step_count} 步，成功调用 ${counts.tool_calls} 个只读工具。</p>
      <div class="inline">
        <a class="button primary small" href="/detail/${encodeURIComponent(reviewId)}">打开原因树</a>
        <a class="button ghost small" href="/reviews/${encodeURIComponent(reviewId)}/card">导出 Markdown</a>
      </div>`;
    $("plan-box").classList.remove("hidden");
    $("plan-box").innerHTML = `<h2>本次计划</h2><ol class="trace">${data.plan
      .map(
        (step) =>
          `<li><b>${escapeHtml(step.action)}</b> ${escapeHtml(step.tool || "")} · ${escapeHtml(
            step.reason,
          )}</li>`,
      )
      .join("")}</ol>`;
    $("run-status").textContent = "完成";
    await refreshList();
  } catch (error) {
    $("run-status").textContent = "失败";
    showError(error.message);
  } finally {
    $("run-agent").disabled = false;
  }
}

async function refreshList() {
  try {
    const response = await fetch("/reviews");
    const items = await response.json();
    const box = $("review-list");
    if (!items.length) {
      box.textContent = "暂无复核记录。";
      return;
    }
    box.innerHTML = items
      .map(
        (item) => `
        <div class="list-row">
          <div><a href="/detail/${encodeURIComponent(item.review_id)}">${escapeHtml(
          item.review_id,
        )}</a><br><small>${escapeHtml(item.case_id)}</small></div>
          <div><span class="pill">${escapeHtml(item.status)}</span>
          <small>差评 ${item.negatives} · 维度 ${item.aspects} · 系统性 ${item.systemic}</small></div>
        </div>`,
      )
      .join("");
  } catch (error) {
    $("review-list").textContent = `历史读取失败：${error.message}`;
  }
}

$("load-sample").addEventListener("click", loadSample);
$("run-agent").addEventListener("click", runAgent);
$("refresh-list").addEventListener("click", refreshList);
refreshList();
