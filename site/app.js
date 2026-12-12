// Loads Pyodide, writes the model, the Lambda's code and the chosen logs into its file system, and runs site/run.py.
// Everything stays in the browser. All text from logs is shown with textContent, never as HTML.
const PYODIDE = "https://cdn.jsdelivr.net/pyodide/v314.0.8/full/";
const $ = (s) => document.querySelector(s);
let site = null, cfg = null, py = null;
const LAB = "the lab attack logs";

function status(text, error = false) {
  $("#status").textContent = text;
  $("#status").classList.toggle("error", error);
}

function el(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  Object.assign(e, props);
  for (const k of kids) e.append(k);
  return e;
}

async function get(path, kind = "json") {
  const r = await fetch(path);
  if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`);
  return kind === "json" ? r.json() : kind === "text" ? r.text() : new Uint8Array(await r.arrayBuffer());
}

const day = (t) => new Date(t * 1000).toISOString().slice(0, 16).replace("T", " ");

async function showModel() {
  site = await get("files.json");
  cfg = await get("repo/site-config.json");
  const m = await get(`repo/${cfg.model_dir}/manifest.json`);
  const t = m.training || {}, q = m.quality || {};
  const rows = [["Model", m.model_version], ["Pinned manifest SHA-256", cfg.sha.slice(0, 16) + "…"],
    ["Learned from", `${t.windows} one-minute windows, ${t.principals} identity`], ["Period", `${day(t.first_window)} to ${day(t.last_window)} UTC`],
    ["Source", t.source], ["Lambda settings", `cooldown ${cfg.lambda_settings.COOLDOWN_SECONDS / 60} min, alert at ${cfg.lambda_settings.ALERT_MIN_RISK}+`]];
  $("#model").replaceChildren(...rows.map(([k, v]) => el("div", {}, el("dt", { textContent: k }), el("dd", { textContent: String(v ?? "-") }))));
  const d = $("#deployable");
  d.replaceChildren(el("span", { className: "badge " + (q.deployable ? "ok" : "medium"), textContent: q.deployable ? "Deployable by the project's checks" : "Not deployable by the project's checks" }));
  if (!q.deployable) d.append(el("ul", { className: "why" }, ...(q.not_deployable_because || []).map((x) => el("li", { textContent: x }))));
  showProgress(q, cfg.thresholds);
  if (site.repo) {
    const u = `https://github.com/${site.repo}`;
    $("#footer").replaceChildren("Deployed from ", el("a", { href: u, textContent: site.repo }),
      site.commit ? ` (commit ${site.commit})` : "", " by the ", el("a", { href: `${u}/actions/workflows/deploy-lab-model.yml`, textContent: "deploy lab model" }),
      " workflow. How the model was made and its limits: ", el("a", { href: `${u}/blob/main/LAB_MODEL.md`, textContent: "LAB_MODEL.md" }), ".");
  }
}

function showProgress(q, t) {
  if (!t) return;
  const f = q.false_alarms_later || {};
  const measured = typeof f.pooled === "number";
  const pct = (x) => (x * 100).toFixed(2) + "%";
  const rows = [
    ["Normal one-minute windows", (q.benign ?? 0).toLocaleString("en"), t.min_windows.toLocaleString("en") + "+", (q.benign ?? 0) >= t.min_windows],
    ["Active days", q.active_days ?? 0, t.min_days + "+", (q.active_days ?? 0) >= t.min_days],
    ["Weekdays seen", q.weekdays ?? 0, String(t.weekdays), (q.weekdays ?? 0) >= t.weekdays],
    ["False alarms on the last 30%", measured ? pct(f.pooled) : `not measured (needs ${t.min_split}+ windows)`, "at most " + pct(t.max_false),
      measured && f.pooled <= t.max_false],
  ];
  if (measured) rows.push(["Clock and identity checks", `${q.clock_stable ? "pass" : "fail"} / ${q.identity_stable ? "pass" : "fail"}`, "pass / pass",
    !!(q.clock_stable && q.identity_stable)]);
  $("#progress-rows").replaceChildren(...rows.map(([k, now, need, ok]) => el("tr", {}, el("td", { textContent: k }),
    el("td", { className: "num", textContent: String(now) }), el("td", { className: "num", textContent: need }),
    el("td", { className: "state " + (ok ? "met" : "todo"), textContent: ok ? "met" : "not yet" }))));
  $("#progress-note").textContent = q.deployable ? "Every check passed on real traffic from this account." :
    "These numbers come from the normal activity in lab_logs/normal. Each push of more normal logs retrains the model on GitHub and updates this page. " +
    "The badge turns green only when every check passes.";
  $("#progress").hidden = false;
}

async function python() {
  if (py) return py;
  status("Loading Python in your browser (first time only)…");
  const { loadPyodide } = await import(PYODIDE + "pyodide.mjs");
  const p = await loadPyodide({ indexURL: PYODIDE });
  status("Loading numpy and pandas…");
  await p.loadPackage(["numpy", "pandas"]);
  status("Loading the model and the Lambda's code…");
  await Promise.all(site.files.map(async (f) => {
    const dest = "/repo/" + f;
    p.FS.mkdirTree(dest.slice(0, dest.lastIndexOf("/")));
    p.FS.writeFile(dest, await get("repo/" + f, "bytes"));
  }));
  p.runPython(await get("run.py", "text"));
  py = p;
  return py;
}

function busy(on) {
  $("#lab").disabled = on;
  $("#pick").disabled = on;
}

async function run(label, prepare) {
  busy(true);
  try {
    const p = await python();
    const folder = await prepare(p);
    status(`Scoring ${label}…`);
    await new Promise((r) => setTimeout(r, 30));          // let the message paint: scoring blocks the page for a moment
    const t0 = performance.now();
    const out = JSON.parse(p.globals.get("score")(folder));
    render(out, label);
    status(`Scored ${label} in ${((performance.now() - t0) / 1000).toFixed(1)} s.`);
  } catch (e) {
    const lines = String(e.message || e).trim().split("\n");
    status("Could not score: " + lines[lines.length - 1], true);
    console.error(e);
  } finally {
    busy(false);
  }
}

function tile(n, text) {
  return el("div", { className: "tile" }, el("b", { textContent: String(n) }), el("span", { textContent: text }));
}

function render(r, label) {
  $("#results").hidden = false;
  $("#results-src").textContent = `Source: ${label}.`;
  $("#tiles").replaceChildren(tile(r.windows_scored, "windows scored"), tile(r.flagged, "windows flagged"),
    tile(r.alerts_sent, "alerts published to SNS"), tile(r.held_by_cooldown, "held back by the cooldown"), tile(r.ml_alerts, "flagged by the ML itself"));
  $("#rows").replaceChildren(...r.flagged_windows.map((w) => el("tr", {},
    el("td", { textContent: w.window_utc }), el("td", { textContent: w.who, title: w.principal }), el("td", { textContent: w.logs }),
    el("td", { className: "num", textContent: String(w.deletes) }),
    el("td", {}, el("span", { className: "badge " + w.risk, textContent: w.risk })),
    el("td", { textContent: w.sent ? "sent" : "held" }),
    el("td", { className: "reasons" }, ...w.reasons.flatMap((x, i) => (i ? [el("br"), x.replace(/^RULE /, "")] : [x.replace(/^RULE /, "")]))))));
  $("#none").hidden = r.flagged_windows.length > 0;
  $("#ci").hidden = true;
  if (label === LAB) {
    get("lab-report.json").then((c) => {
      const same = c.windows_scored === r.windows_scored && c.flagged === r.flagged && c.alerts_sent === r.alerts_sent;
      $("#ci").textContent = `The deploy workflow scored the same logs on GitHub Actions${site.commit ? " (commit " + site.commit + ")" : ""}: ` +
        `${c.windows_scored} windows, ${c.flagged} flagged, ${c.alerts_sent} alerts. ${same ? "Same result as this browser." : "Different from this browser."}`;
      $("#ci").hidden = false;
    }).catch(() => {});
  }
}

$("#lab").addEventListener("click", () => run(LAB, async () => "/repo/" + cfg.logs_dir));
$("#pick").addEventListener("change", (ev) => {
  const files = [...ev.target.files];
  ev.target.value = "";
  if (!files.length) return;
  const label = files.length === 1 ? files[0].name : `${files.length} files`;
  run(label, async (p) => {
    p.runPython("import shutil, os; shutil.rmtree('/logs', ignore_errors=True); os.makedirs('/logs')");
    for (const [i, f] of files.entries()) {
      const name = `${i}_` + f.name.replace(/[^A-Za-z0-9._-]/g, "_").slice(-100);
      p.FS.writeFile("/logs/" + name, new Uint8Array(await f.arrayBuffer()));
    }
    return "/logs";
  });
});

showModel().catch((e) => status("Could not load the model: " + e.message, true));
