document.addEventListener('DOMContentLoaded', async function () {
    // Inject CSS for IPO Released row highlighting
    // Removed duplicate inline injection since ipo-released-row is handled natively in app.css

    // Update headers: Move Released to start, Add Analyst Decision & View
    const adminTable = document.getElementById('tableAdmin');
    if (adminTable) {
        const headerRow = adminTable.querySelector('thead tr');
        if (headerRow) {
            // Move Released header to start if it exists
            const releasedHeader = Array.from(headerRow.children).find(th => th.textContent.toLowerCase().includes('released'));
            if (releasedHeader) {
                headerRow.insertBefore(releasedHeader, headerRow.firstElementChild);
            }

            // Add Analyst Decision and View headers after Analyst header
            const analystHeader = Array.from(headerRow.children).find(th => th.textContent.toLowerCase().includes('analyst'));
            if (analystHeader) {
                const decisionTh = document.createElement('th');
                decisionTh.textContent = 'Analyst Decision';
                decisionTh.classList.add('admin-analyst-decision-column');
                analystHeader.after(decisionTh);
            }
        }
    }

    const loader = document.getElementById('loaderOverlay');
    const statusAlert = document.getElementById('statusAlert');
    
    // --- MODAL OPTIMIZATION START ---
    // Get modal elements once
    const commentModalEl = document.getElementById('commentModal');
    const modalCommentEl = document.getElementById('modalComment');
    
    // Create one bootstrap modal instance and reuse it
    const commentModal = commentModalEl ? new bootstrap.Modal(commentModalEl) : null;
    // --- MODAL OPTIMIZATION END ---
    
    const modalSaveBtn = document.getElementById('modalCommentSaveBtn');

    // --- ADMIN COMMENT MODAL LOGIC ---
    // Delegate click on admin comment button to open modal
    document.addEventListener('click', function(e) {
        if (e.target && e.target.classList.contains('admin-comment-btn')) {
            e.preventDefault();
            const btn = e.target;
            // Store reference to the button for saving later
            commentModalEl._currentBtn = btn;
            // Set modal textarea value
            if (modalCommentEl) {
                modalCommentEl.value = btn.dataset.comment || '';
                setTimeout(() => { modalCommentEl.focus(); modalCommentEl.select(); }, 200);
            }
            // Show modal
            if (commentModal) commentModal.show();
        }
    });

    // Save modal comment back to input
    if (modalSaveBtn && commentModalEl && modalCommentEl) {
        modalSaveBtn.addEventListener('click', function() {
            const btn = commentModalEl._currentBtn;
            if (btn) {
                btn.dataset.comment = modalCommentEl.value;
                btn.textContent = (modalCommentEl.value && modalCommentEl.value !== '-') ? 'Edit Text' : 'Enter Text';
                // Optionally, trigger a custom event or call saveChanges here if needed
            }
            if (commentModal) commentModal.hide();
        });
    }

    function showAlert(message, type = 'danger') {
        statusAlert.className = `alert alert-${type}`;
        statusAlert.innerHTML = message;
        statusAlert.classList.remove('d-none');
        setTimeout(() => statusAlert.classList.add('d-none'), 8000);
    }

    // --- SEBI CSV UPLOAD LOGIC ---
    const uploadSebiCsvBtn = document.getElementById('uploadSebiCsvBtn');
    const sebiCsvFile = document.getElementById('sebiCsvFile');

    if (uploadSebiCsvBtn && sebiCsvFile) {
        uploadSebiCsvBtn.addEventListener('click', () => {
            sebiCsvFile.click();
        });

        sebiCsvFile.addEventListener('change', async (e) => {
            const file = e.target.files[0];
            if (!file) return;

            const formData = new FormData();
            formData.append('file', file);

            loader.classList.remove('d-none');
            try {
                const response = await fetch('/ipo/api/admin/upload-sebi-csv', {
                    method: 'POST',
                    body: formData
                });
                
                const result = await response.json();
                if (!response.ok) throw new Error(result.error || `Upload failed with status: ${response.status}`);
                
                showAlert(result.message || 'Upload successful!', 'success');
                
                // Reload page after successful upload
                setTimeout(() => window.location.reload(), 1500);
            } catch (error) {
                console.error('Error uploading CSV:', error);
                showAlert(error.message);
            } finally {
                loader.classList.add('d-none');
                sebiCsvFile.value = ''; // Reset file input
            }
        });
    }
    // --- END SEBI CSV UPLOAD LOGIC ---

    loader.classList.remove('d-none');

    let allStocks = [];
    let allUsers = [];

    try {
        const [stocksRes, usersRes] = await Promise.all([
            fetch('/ipo/api/stocks'),
            fetch('/ipo/api/users')
        ]);

        if (!stocksRes.ok) throw new Error(`Failed to load stock data: ${stocksRes.statusText}`);
        if (!usersRes.ok) throw new Error(`Failed to load user data: ${usersRes.statusText}`);

        const stocksData = await stocksRes.json();
        const usersData = await usersRes.json();
        
        allStocks = stocksData.data || [];
        allUsers = usersData.data || [];

        setupFilters(allStocks, allUsers);
        if (window.adminRefilter) window.adminRefilter(); else populateTable(allStocks, allUsers);

    } catch (error) {
        console.error('Error initializing admin panel:', error);
        showAlert('Failed to load initial data. Please try refreshing.');
    } finally {
        loader.classList.add('d-none');
    }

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

    function populateTable(stocks, users) {
        const tableBody = document.getElementById('tableAdmin')?.getElementsByTagName('tbody')[0];
        if (!tableBody) {
            console.error('Admin table body not found!');
            return;
        }

        tableBody.innerHTML = ''; // Clear existing rows

        if (stocks.length === 0) {
            const cols = document.querySelectorAll('#tableAdmin thead th').length || 10;
            tableBody.innerHTML = `<tr><td colspan="${cols}" class="text-center">No data available.</td></tr>`;
            return;
        }

        stocks.forEach(ipo => {
            const row = tableBody.insertRow();
            row.dataset.company = ipo.company_name;
            if (ipo.ipo_released) {
                row.classList.add('ipo-released-row');
            }

            // IPO Released? Checkbox
            const releasedCell = row.insertCell();
            const releasedCheckbox = document.createElement('input');
            releasedCheckbox.type = 'checkbox';
            releasedCheckbox.className = 'ipo-released-checkbox';
            releasedCheckbox.checked = ipo.ipo_released === true;
            releasedCheckbox.title = 'Mark as IPO Released';
            releasedCell.appendChild(releasedCheckbox);

            row.insertCell().textContent = ipo.date || '-';
            const companyCell = row.insertCell();
            companyCell.innerHTML = /^https?:\/\//i.test(ipo.source_link || '')
                ? `<a href="${ipo.source_link}" target="_blank" rel="noopener" class="company-link" title="Open the SEBI filing page">${ipo.company_name || '-'}</a>`
                : (ipo.company_name || '-');
            row.insertCell().innerHTML = ipo.agent_verdict
                ? `<span class="av av-${String(ipo.agent_verdict).toLowerCase().replace(/\s+/g, '-')}">${ipo.agent_verdict}</span>` : '-';
            row.insertCell().innerHTML = ipo.two_pager_id
                ? `<button type="button" class="st-tp st-tp-open" data-tp="${ipo.two_pager_id}"><i class="bi bi-file-earmark-text"></i> Open</button>` : '-';

            const analystCell = row.insertCell();
            const analystSelect = document.createElement('select');
            analystSelect.className = 'form-select form-select-sm';
            analystSelect.innerHTML = '<option value="">- Unassigned -</option>' + users.map(u => `<option value="${u.username}" ${ipo.analyst_name === u.username ? 'selected' : ''}>${u.username}</option>`).join('');
            analystCell.appendChild(analystSelect);

            // Analyst Decision Column
            const analystDecisionCell = row.insertCell();
            analystDecisionCell.classList.add('admin-analyst-decision-column');
            analystDecisionCell.innerHTML = `<span class="badge badge-${(ipo.analyst_decision || 'none').toLowerCase().replace(/\s+/g, '-')}">${ipo.analyst_decision || '-'}</span>`;

            // Admin Decision Column
            const decisionCell = row.insertCell();
            const decisionSelect = document.createElement('select');
            decisionSelect.className = 'form-select form-select-sm';
            const decisions = ['Under Research', 'Approved', 'Rejected'];
            decisionSelect.innerHTML = decisions.map(d => `<option value="${d}" ${ipo.admin_decision === d ? 'selected' : ''}>${d}</option>`).join('');
            decisionCell.appendChild(decisionSelect);

            const commentCell = row.insertCell();
            const commentBtn = document.createElement('button');
            commentBtn.type = 'button';
            commentBtn.className = 'btn btn-outline-secondary btn-sm admin-comment-btn';
            commentBtn.dataset.comment = ipo.admin_comment || '';
            commentBtn.textContent = (ipo.admin_comment && ipo.admin_comment !== '-') ? 'Edit Text' : 'Enter Text';
            commentCell.appendChild(commentBtn);

            const actionCell = row.insertCell();
            const saveButton = document.createElement('button');
            saveButton.innerHTML = '<i class="bi bi-check-lg"></i> Submit';
            saveButton.className = 'btn btn-success btn-sm';
            saveButton.onclick = () => saveChanges(row, analystSelect, decisionSelect, commentBtn.dataset.comment || '', releasedCheckbox);
            actionCell.appendChild(saveButton);
        });
    }

    function setupFilters(stocks, users) {
        const searchInput = document.getElementById('adminSearch');
        const typeSelect = document.getElementById('adminIpoType');

        const showListed = document.getElementById('adminShowListed');
        const filterData = () => {
            const searchTerm = searchInput.value.toLowerCase().trim();
            const typeFilter = typeSelect.value;
            const includeListed = !!(showListed && showListed.checked);

            const filteredStocks = stocks.filter(s => {
                const matchesSearch = !searchTerm ||
                    (s.company_name && s.company_name.toLowerCase().includes(searchTerm)) ||
                    (s.analyst_name && s.analyst_name.toLowerCase().includes(searchTerm));

                const matchesType = !typeFilter || s.ipo_type === typeFilter;
                // Listed IPOs (marked IPO Released) live in the Listed IPOs tab.
                const matchesListed = includeListed || !s.ipo_released;

                return matchesSearch && matchesType && matchesListed;
            });

            populateTable(filteredStocks, users);
        };
        window.adminRefilter = filterData;

        searchInput.addEventListener('input', filterData);
        typeSelect.addEventListener('change', filterData);
        if (showListed) showListed.addEventListener('change', filterData);
    }

    async function saveChanges(row, analystSelect, decisionSelect, commentValue, releasedCheckbox) {
        const loader = document.getElementById('loaderOverlay');
        const statusAlert = document.getElementById('statusAlert');
        
        function showAlert(message, type = 'danger') {
            statusAlert.className = `alert alert-${type}`;
            statusAlert.textContent = message;
            statusAlert.classList.remove('d-none');
            setTimeout(() => statusAlert.classList.add('d-none'), 4000);
        }
        
        loader.classList.remove('d-none');

        const companyName = row.dataset.company;
        const analystName = analystSelect.value;
        const adminDecision = decisionSelect.value;
        const adminComment = commentValue;
        const ipoReleased = releasedCheckbox ? releasedCheckbox.checked : false;

        try {
            const response = await fetch('/ipo/api/admin/update', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    ipo_id: companyName,
                    analyst_id: analystName,
                    admin_decision: adminDecision,
                    admin_comment: adminComment,
                    ipo_released_status: ipoReleased
                })
            });

            const result = await response.json();
            
            if (!response.ok) {
                throw new Error(result.error || `Update failed with status: ${response.status}`);
            }

            showAlert(result.message || 'Update successful!', 'success');
            
            const stockToUpdate = allStocks.find(s => s.company_name === companyName);
            if (stockToUpdate) {
                stockToUpdate.analyst_name = analystName;
                stockToUpdate.admin_decision = adminDecision;
                stockToUpdate.admin_comment = adminComment;
                stockToUpdate.ipo_released = ipoReleased;
            }

            if (ipoReleased) {
                row.classList.add('ipo-released-row');
                showAlert('Marked as listed; it now appears in the Listed IPOs tab.', 'success');
            } else {
                row.classList.remove('ipo-released-row');
            }
            // Listed rows leave the Admin Panel unless "Show listed IPOs" is ticked.
            setTimeout(() => { if (window.adminRefilter) window.adminRefilter(); }, 1200);

        } catch (error) {
            console.error('Error saving changes:', error);
            showAlert(error.message);
        } finally {
            loader.classList.add('d-none');
        }
    }

    // Two-pager drawer from the Open button
    document.addEventListener('click', function(e) {
        const btn = e.target.closest('#tableAdmin .st-tp[data-tp]');
        if (btn && window.stOpenTwoPager) { e.preventDefault(); window.stOpenTwoPager(parseInt(btn.dataset.tp, 10)); }
    });

    // IPO Released? Checkbox logic
    document.addEventListener('change', async function(e) {
        if (e.target && e.target.classList.contains('ipo-released-checkbox')) {
            const checkbox = e.target;
            const row = checkbox.closest('tr');
            
            const selects = row.querySelectorAll('select');
            const analystSelect = selects[0];
            const decisionSelect = selects[1];
            const commentBtn = row.querySelector('.admin-comment-btn');
            const commentValue = commentBtn ? (commentBtn.dataset.comment || '') : '';

            let confirmed = checkbox.checked 
                ? confirm('Are you sure you want to mark this IPO as released?')
                : confirm('Unmark IPO as released?');

            if (confirmed) {
                await saveChanges(row, analystSelect, decisionSelect, commentValue, checkbox);
            } else {
                checkbox.checked = !checkbox.checked;
            }
        }
    });
});