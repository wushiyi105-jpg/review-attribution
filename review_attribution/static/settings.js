const $ = (id) => document.getElementById(id);

function status(message, error = false) {
  $("settings-status").textContent = message;
  $("settings-status").style.color = error ? "#a12622" : "";
}

function render(view) {
  const labels = {
    environment: "环境变量（逐字段优先）",
    database: "SQLite 保存值",
    mixed: "环境变量 + SQLite 混合",
    unset: "未配置",
  };
  $("v-source").textContent = labels[view.source] || view.source;
  $("v-base").textContent = view.base_url || "未配置";
  $("v-model").textContent = view.model || "未配置";
  $("v-key").textContent = view.key_masked || "未配置";
  $("v-updated").textContent = view.updated_at || "—";
  $("settings-source").textContent = labels[view.source] || view.source;
  $("base-url").value = view.base_url || "";
  $("model-name").value = view.model || "";
}

async function load() {
  try {
    const response = await fetch("/api/settings");
    render(await response.json());
  } catch (error) {
    status(`读取失败：${error.message}`, true);
  }
}

async function save() {
  const base_url = $("base-url").value.trim();
  const model = $("model-name").value.trim();
  const api_key = $("api-key").value.trim();
  if (!base_url || !model) {
    status("Base URL 与模型名都不能为空", true);
    return;
  }
  try {
    const response = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ base_url, model, api_key: api_key || null }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "保存失败");
    $("api-key").value = "";
    render(data);
    status(data.has_key ? `已保存，密钥 ${data.key_masked}` : "已保存，未设置密钥");
  } catch (error) {
    status(error.message, true);
  }
}

async function probe() {
  status("探测中…");
  try {
    const response = await fetch("/api/settings/probe", { method: "POST" });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "探测失败");
    status(`探测成功：${data.model}`);
  } catch (error) {
    status(error.message, true);
  }
}

async function clearKey() {
  try {
    const response = await fetch("/api/settings/clear-key", { method: "POST" });
    const data = await response.json();
    render(data);
    status("密钥已清除", false);
  } catch (error) {
    status(error.message, true);
  }
}

$("save-settings").addEventListener("click", save);
$("probe-settings").addEventListener("click", probe);
$("clear-key").addEventListener("click", clearKey);
load();
