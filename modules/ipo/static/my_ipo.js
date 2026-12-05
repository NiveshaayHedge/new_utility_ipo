const $ = (sel, root = document) => root.querySelector(sel);
const show = (el) => el && el.classList.remove("d-none");
const hide = (el) => el && el.classList.add("d-none");

async function fetchJSON(url, opts = {}) {
  try {
    const res = await fetch(url, {
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  } catch (err) {
    console.error("fetchJSON error:", err);
    throw err;
  }
}

const loaderEl = $("#loaderOverlay");
const loaderTextEl = $("#loaderText");
function showLoader(text = "Loading…") {
  if (loaderTextEl) loaderTextEl.textContent = text;
  show(loaderEl);
}
function hideLoader() { hide(loaderEl); }
function showAlert(msg, variant = "info", ms = 4000) {
  const el = $("#statusAlert");
  el.textContent = msg;
  el.className = `alert alert-${variant}`;
  show(el);
  setTimeout(() => hide(el), ms);
}

const isHttpUrl = (v) => typeof v === "string" && /^https?:\/\//i.test(v.trim());
const linkOrDash = (v, label) =>
  v && isHttpUrl(v)
    ? `<a href="${v}" target="_blank" rel="noopener">${label}</a>`
    : "";

function formatDateWithIcon(r) {
  const baseDate = r.date ?? "";
  if (r.research_pdf && isHttpUrl(r.research_pdf)) {
    return `${baseDate} <span class="text-success ms-1" title="Research uploaded"><i class="bi bi-check-circle-fill"></i></span>`;
  }
  return `${baseDate} <span class="text-muted ms-1" title="Pending"><i class="bi bi-circle"></i></span>`;
}

async function buildMyWork() {
  const tbody = $("#myWorkTable tbody");
  const decisions = ["Under Research", "Completed"]; // This is no longer used directly for the dropdown
  const analystDecisions = ["Under Research", "Proceed", "Avoid"];

  async function load() {
    showLoader("Loading assignments…");
    try {
        const resp = await fetchJSON("/ipo/api/mywork/entries");
        tbody.innerHTML = resp.map((r) => {
          if (!r.company_name) return "";
          const fileLink = linkOrDash(r.research_pdf, "Report");
          const analystDecisionSelect = `<select class="form-select form-select-sm" data-role="analyst-decision">
            ${analystDecisions.map(d => `<option ${d === (r.analyst_decision || "Under Research") ? "selected" : ""}>${d}</option>`).join("")}
          </select>`;
          const verdict = r.agent_verdict
            ? `<span class="av av-${String(r.agent_verdict).toLowerCase().replace(/\s+/g, '-')}">${r.agent_verdict}</span>` : '-';
          const twoPager = r.two_pager_id
            ? `<button type="button" class="st-tp st-tp-open" data-tp="${r.two_pager_id}"><i class="bi bi-file-earmark-text"></i> Open</button>` : '-';
          return `<tr data-id="${r.company_name}" data-company-row="${r.company_name}">
            <td data-role="datecell">${formatDateWithIcon(r)}</td>
            <td>${r.company_name}</td>
            <td>${verdict}</td>
            <td>${twoPager}</td>
            <td><span class="badge badge-${(r.ipo_type || 'none').toLowerCase().replace(/\s+/g, '-')}">${r.ipo_type || '-'}</span></td>
            <td>${analystDecisionSelect}</td>
            <td>
                <button class="btn btn-primary btn-sm edit-analyst-view-btn" data-ipo-id="${r.company_name}" data-analyst-view="${r.analyst_view || ''}">Enter text</button>
            </td>
            <td data-role="filecell" class="research-file-cell">
              <div class="file-upload-center">
                <span data-role="file-link-container">${fileLink}</span>
                <button type="button" class="btn btn-outline-secondary btn-sm ms-2" data-role="upload-btn">Upload File</button>
                <input type="file" class="d-none" accept=".pdf,.doc,.docx,.csv,.xls,.xlsx,.txt" data-role="file">
                <span class="badge bg-success ms-2 d-none" data-role="file-success">File uploaded</span>
              </div>
            </td>
            <td>
                <button class="btn btn-sm btn-primary" data-role="save">Submit</button>
                <span class="spinner-border spinner-border-sm d-none" data-role="spin"></span>
            </td>
          </tr>`;
        }).join("");
    } catch (err) {
      showAlert("Failed to load assignments: " + err.message, "danger");
    } finally {
      hideLoader();
    }
  }

  async function presign(file) {
    if (!file || !file.name) throw new Error("No file selected.");
    const payload = { file_name: file.name, content_type: file.type || "application/octet-stream" };
    return await fetchJSON("/ipo/api/mywork/presign", { method: "POST", body: JSON.stringify(payload) });
  }

  async function uploadToS3(url, fields, file) {
    const formData = new FormData();
    Object.entries(fields).forEach(([k, v]) => formData.append(k, v));
    formData.append("file", file);
    const res = await fetch(url, { method: "POST", body: formData });
    if (!res.ok) throw new Error(`S3 upload failed: ${res.statusText}`);
  }

  tbody.addEventListener("click", async (e) => {
    // Two-pager drawer
    const tpBtn = e.target.closest(".st-tp[data-tp]");
    if (tpBtn) {
      e.preventDefault();
      if (window.stOpenTwoPager) window.stOpenTwoPager(parseInt(tpBtn.dataset.tp, 10));
      return;
    }
    // Upload button logic
    const uploadBtn = e.target.closest("button[data-role='upload-btn']");
    if (uploadBtn) {
      const tr = uploadBtn.closest("tr");
      const fileInput = tr.querySelector("[data-role='file']");
      fileInput.click();
      return;
    }
    // Save button logic
    const btn = e.target.closest("button[data-role='save']");
    if (!btn) return;
    const tr = btn.closest("tr");
    const spin = tr.querySelector("[data-role='spin']");
    const analystDecSel = tr.querySelector("[data-role='analyst-decision']");
    const analystViewBtn = tr.querySelector(".edit-analyst-view-btn");
    const analystView = analystViewBtn.getAttribute("data-analyst-view");
    const fileInput = tr.querySelector("[data-role='file']");
    const fileLinkContainer = tr.querySelector("[data-role='file-link-container']");
    const fileSuccess = tr.querySelector("[data-role='file-success']");
    const dateCell = tr.querySelector("[data-role='datecell']");
    try {
      btn.disabled = true;
      show(spin);
      const formData = new FormData();
      formData.append("ipo_id", tr.dataset.id);
      formData.append("analyst_decision", analystDecSel.value);
      formData.append("analyst_view", analystView);
      if (fileInput?.files?.[0]) {
        formData.append("research_file", fileInput.files[0]);
      }
      const resp = await fetch("/ipo/api/mywork/update", {
        method: "POST",
        body: formData
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || "Save failed");
      if (data.research_pdf) {
        fileLinkContainer.innerHTML = linkOrDash(data.research_pdf, "Report");
        fileInput.value = "";
        dateCell.innerHTML = formatDateWithIcon({ ...data, date: data.date, research_pdf: data.research_pdf });
        fileSuccess.classList.remove("d-none");
      }
      showAlert("Saved ✅", "success");
    } catch (err) {
      showAlert(err.message || "Save failed", "danger", 7000);
    } finally {
      btn.disabled = false;
      hide(spin);
    }
  });
  
  // Show 'File uploaded' badge when a file is selected
  tbody.addEventListener("change", (e) => {
    const fileInput = e.target.closest("input[type='file'][data-role='file']");
    if (fileInput) {
      const tr = fileInput.closest("tr");
      const fileSuccess = tr.querySelector("[data-role='file-success']");
      if (fileInput.files && fileInput.files.length > 0) {
        fileSuccess.classList.remove("d-none");
      } else {
        fileSuccess.classList.add("d-none");
      }
    }
  });

  await load();
}

window.onload = async () => {
  // Remove IPO Released header if it exists
  const table = document.getElementById('myWorkTable');
  if (table) {
      const headerRow = table.querySelector('thead tr');
      if (headerRow) {
          const releasedHeader = Array.from(headerRow.children).find(th => th.textContent.toLowerCase().includes('released'));
          if (releasedHeader) releasedHeader.remove();
      }
  }

  await buildMyWork();

    const analystViewModal = new bootstrap.Modal(document.getElementById('analystViewModal'));
    const analystViewText = document.getElementById('analyst-view-text');
    const analystViewIpoId = document.getElementById('analyst-view-ipo-id');
    
    document.getElementById('myWorkTable').addEventListener('click', function(e) {
        if (e.target.classList.contains('edit-analyst-view-btn')) {
            const ipoId = e.target.getAttribute('data-ipo-id');
            const analystView = e.target.getAttribute('data-analyst-view');
            
            analystViewText.value = analystView;
            analystViewIpoId.value = ipoId;
            
            analystViewModal.show();
        }
    });

    document.getElementById('saveAnalystView').addEventListener('click', async function() {
        const ipoId = analystViewIpoId.value;
        const analystView = analystViewText.value;

        const editBtn = document.querySelector(`.edit-analyst-view-btn[data-ipo-id="${ipoId}"]`);
        if (editBtn) {
            editBtn.setAttribute('data-analyst-view', analystView);
        }
        
        analystViewModal.hide();
    });

  const topScrollbar = document.querySelector('.scroll-wrapper');
  const tableContainer = document.querySelector('.table-container, .table-responsive');
  if(topScrollbar && tableContainer){
      const table = tableContainer.querySelector('table');
      if(table){
        const tableWidth = table.offsetWidth;
        topScrollbar.querySelector('.scroll-wrapper-inner').style.width = tableWidth + 'px';
      }

      topScrollbar.addEventListener('scroll', function() {
          tableContainer.scrollLeft = topScrollbar.scrollLeft;
      });

      tableContainer.addEventListener('scroll', function() {
          topScrollbar.scrollLeft = tableContainer.scrollLeft;
      });
  }
};