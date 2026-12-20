/*
============================================================
SPMS - SUPPLIER PAYMENT MANAGEMENT SYSTEM
TRADE INVOICE AUTOMATION

Architecture:
SPMS → Supabase Queue → GitHub Actions → Python → TRM

Features:
- Admin-only invoice requests
- Automatic progress tracking
- Refresh every 30 seconds
- Pakistan Standard Time
- Scheduled worker monitoring
- Excel / CSV import
- Daily Supplier Sheet integration
- Folder matching previews
- Admin approval controls
- No Edge Function dispatch
============================================================
*/

(function (root) {

    "use strict";

    // ======================================================
    // CONFIGURATION
    // ======================================================

    const E = InvoiceEngine;
    const P = SPMSProtocol;

    const DRAFT_KEY = "spms-trm-daily-draft-v1";

    const REFRESH_INTERVAL = 30000;

    // ======================================================
    // GLOBAL VARIABLES
    // ======================================================

    let selectedId = "";
    let imported = null;
    let rawRows = null;
    let blocks = [];
    let workbook = null;
    let context = null;
    let requestBusy = false;
    let sourceNote = "";

    let refreshTimer = null;
    let workerPostingEnabled = false;

    let snapshot = null;
    let jobs = [];
    let refreshed = null;

    let workerSeq = 0;
    let jobSeq = 0;

    // ======================================================
    // DOM HELPERS
    // ======================================================

    const $ = id => document.getElementById(id);

    const val = id => $(id).value.trim();

    const db = () => window.spmsSupabase;

    const esc = value => String(value ?? "").replace(
        /[&<>"']/g,
        character => ({
            "&": "&amp;",
            "<": "&lt;",
            ">": "&gt;",
            '"': "&quot;",
            "'": "&#39;"
        })[character]
    );

    // ======================================================
    // LOCAL DATE
    // ======================================================

    function dateLocal() {

        const d = new Date();

        return [
            d.getFullYear(),
            String(d.getMonth() + 1).padStart(2, "0"),
            String(d.getDate()).padStart(2, "0")
        ].join("-");

    }

    // ======================================================
    // PAKISTAN TIME
    // ======================================================

    function pkt(time) {

        if (!time) {
            return "No record";
        }

        return new Date(time).toLocaleString(
            "en-GB",
            {
                timeZone: "Asia/Karachi",
                day: "2-digit",
                month: "short",
                hour: "2-digit",
                minute: "2-digit",
                second: "2-digit",
                hour12: false
            }
        );

    }

    // ======================================================
    // NEXT SCHEDULED GITHUB WORKER RUN
    // Cron: 7,22,37,52 * * * *
    // ======================================================

    function nextSlot() {

        const d = new Date();

        d.setUTCSeconds(0, 0);

        d.setUTCMinutes(
            d.getUTCMinutes() +
            15 -
            ((d.getUTCMinutes() + 8) % 15)
        );

        return pkt(d);

    }

    // ======================================================
    // SESSION VALIDATION
    // ======================================================

    function sessionOK() {

        if (!context || !context.requireSession()) {

            throw Error(
                "Your SPMS session has expired. Sign in again."
            );

        }

        if (context.current.role !== "Admin") {

            throw Error(
                "Only Admin users may request trade invoices."
            );

        }

    }

    // ======================================================
    // DAILY SUPPLIER SHEET DRAFT
    // ======================================================

    function draft(userId, take = false) {

        try {

            const saved = JSON.parse(
                sessionStorage.getItem(DRAFT_KEY) || "null"
            );

            if (!saved) {
                return null;
            }

            if (
                saved.userId !== userId ||
                Date.now() - saved.time > 30 * 60 * 1000 ||
                !Array.isArray(saved.rows) ||
                saved.rows.length > 1000
            ) {

                sessionStorage.removeItem(DRAFT_KEY);

                return null;

            }

            if (take) {
                sessionStorage.removeItem(DRAFT_KEY);
            }

            return saved;

        } catch {

            sessionStorage.removeItem(DRAFT_KEY);

            return null;

        }

    }

    // ======================================================
    // RESET MODULE
    // ======================================================

    function reset() {

        workerSeq++;
        jobSeq++;

        jobs = [];

        snapshot = null;
        refreshed = null;

        selectedId = "";
        imported = null;
        rawRows = null;
        blocks = [];
        workbook = null;
        context = null;

        sourceNote = "";

        requestBusy = false;
        workerPostingEnabled = false;

        clearInterval(refreshTimer);

        sessionStorage.removeItem(DRAFT_KEY);

    }

    // ======================================================
    // DISPLAY MESSAGE
    // ======================================================

    function message(text, kind = "") {

        const element = $("trmRequestMessage");

        if (!element) {
            return;
        }

        element.textContent = text;

        element.className = "trm-notice " + kind;

        element.hidden = false;

    }

    // ======================================================
    // SELECTED PAYMENT
    // ======================================================

    function selectedRequest() {

        return context?.requests.find(
            request =>
                request.id === selectedId &&
                request.status === "Paid"
        );

    }

    // ======================================================
    // SUPABASE RPC
    // ======================================================

    async function rpc(name, args = {}) {

        sessionOK();

        const { data, error } = await db().rpc(
            name,
            args
        );

        if (error) {

            throw Error(error.message);

        }

        return data;

    }

    // ======================================================
    // QUEUE MESSAGE
    // ======================================================

    async function scheduledQueueMessage() {

        return (
            "Saved to queue. The scheduled GitHub worker " +
            "will check for this request. You can also run " +
            "the process workflow manually in GitHub Actions."
        );

    }

    // ======================================================
    // JOB STATUS LABELS
    // ======================================================

    const badgeStatus = status => ({

        queued: "Queued",

        scanning: "Scanning TRM",

        awaiting_approval: "Ready for approval",

        approved: "Approved / queued",

        verifying: "Verifying",

        posting: "Posting",

        created: "Created",

        needs_review: "Needs review",

        failed: "Failed",

        unknown: "Verify outcome in TRM",

        cancelled: "Cancelled"

    })[status] || status;

    // ======================================================
    // INVOICE PROGRESS TRACKER
    // ======================================================

    function progress() {

        const area = $("trmProgress");

        if (!area) {
            return;
        }

        const pending = jobs.filter(
            job => [
                "queued",
                "scanning",
                "approved",
                "verifying",
                "posting"
            ].includes(job.status)
        );

        const job = pending.find(
            item => [
                "scanning",
                "verifying",
                "posting"
            ].includes(item.status)
        ) ||
        pending[0] ||
        jobs.find(item => item.status !== "cancelled") ||
        jobs[0];

        const last = snapshot?.last_poll_at;

        const facts = [

            [
                "Last worker check",
                snapshot ? pkt(last) : "Unavailable"
            ],

            [
                "Last TRM login",
                snapshot
                    ? pkt(snapshot.last_login_at)
                    : "Unavailable"
            ],

            [
                "Invoice list refreshed",
                refreshed
                    ? pkt(refreshed)
                    : "Unavailable"
            ]

        ];

        if (pending.length) {

            facts.push([
                "Next scheduled run¹",
                nextSlot()
            ]);

        }

        let html = `
            <div class="trm-details">
        `;

        html += facts.map(([key, value]) => `

            <div>

                <small>${esc(key)}</small>

                <b>${esc(value)}</b>

            </div>

        `).join("");

        html += `</div>`;

        if (job) {

            const label =
                job.request_payload?.reference ||
                job.id;

            const elapsed = Math.max(
                0,
                Math.floor(
                    (
                        Date.now() -
                        Date.parse(job.created_at)
                    ) / 60000
                )
            );

            const stages = [

                "queued",
                "scanning",
                "awaiting_approval",
                "approved",
                "verifying",
                "posting",
                "created"

            ];

            const stage = stages.indexOf(job.status);

            let note = job.status_message || "";

            // ==============================================
            // QUEUE DIAGNOSTICS
            // ==============================================

            if (job.status === "queued") {

                note = "Queued for " + elapsed + " min. ";

                if (!snapshot) {

                    note += "Worker status unavailable.";

                } else if (
                    !last ||
                    Date.parse(last) <
                    Date.parse(job.created_at)
                ) {

                    note +=
                        "No worker check recorded since submission.";

                } else {

                    note +=
                        "A worker check was recorded. " +
                        "This request is still waiting to be claimed.";

                }

            } else if (
                job.status === "approved" &&
                snapshot?.posting_enabled === false
            ) {

                note =
                    "Approved. Live posting is disabled.";

            } else if (job.status === "scanning") {

                note =
                    "The worker claimed this request. " +
                    "TRM sign-in or purchase matching is in progress.";

            } else if (job.status === "unknown") {

                note =
                    "Check the invoice directly in TRM " +
                    "before taking further action.";

            }

            html += `

                <div style="overflow-wrap:anywhere">

                    <b>${esc(label)}</b>

                    ·

                    <strong>
                        ${esc(badgeStatus(job.status))}
                    </strong>

                </div>

            `;

            // ==============================================
            // PROGRESS STAGES
            // ==============================================

            if (stage >= 0) {

                const stageLabels = [

                    "Queued",
                    "Scanning",
                    "Review",
                    "Approved",
                    "Verifying",
                    "Posting",
                    "Created"

                ];

                html += `

                    <ol style="
                        display:flex;
                        flex-wrap:wrap;
                        gap:6px;
                        list-style:none;
                        padding:0;
                        margin:12px 0;
                    ">

                `;

                html += stageLabels.map(
                    (name, index) => `

                        <li

                            ${index === stage
                                ? 'aria-current="step"'
                                : ""}

                            class="trm-badge ${
                                index < stage
                                    ? "good"
                                    : ""
                            }"

                            style="${
                                index === stage
                                    ? "background:var(--burgundy,#542331);color:white;"
                                    : ""
                            }"

                        >

                            ${index < stage ? "✓ " : ""}

                            ${name}

                        </li>

                    `
                ).join("");

                html += `</ol>`;

            }

            html += `

                <p style="margin:8px 0">

                    ${esc(note)}

                </p>

                <small>

                    Submitted ${esc(pkt(job.created_at))}

                    ·

                    Updated ${esc(pkt(job.updated_at))}

                </small>

            `;

        }

        html += `

            <p class="muted" style="margin-bottom:0">

                Pakistan time · Refreshes every 30 seconds
                while visible.

                ${
                    pending.length
                        ? "¹ GitHub runs may be delayed."
                        : ""
                }

            </p>

        `;

        if (area.innerHTML !== html) {

            area.innerHTML = html;

        }

    }

    // ======================================================
    // CHECK WORKER CONNECTION
    // ======================================================

    async function checkConnection() {

        const seq = ++workerSeq;

        const status = $("trmConnectionStatus");

        if (!status) {
            return;
        }

        status.textContent = "Checking GitHub worker…";

        status.className = "trm-badge";

        workerPostingEnabled = false;

        document.querySelectorAll(
            "[data-trm-approve]"
        ).forEach(button => {

            button.disabled = true;

        });

        try {

            const data = await rpc(
                "spms_trm_worker_status"
            );

            if (
                !status.isConnected ||
                seq !== workerSeq
            ) {
                return;
            }

            snapshot = data;

            progress();

            if (!data?.last_poll_at) {

                status.textContent = "Worker not started";

                status.className = "trm-badge warn";

                $("trmWorkerInfo").textContent =
                    "No worker check has been recorded. " +
                    "Check the GitHub Actions workflow.";

                return;

            }

            workerPostingEnabled =
                data.posting_enabled === true;

            document.querySelectorAll(
                "[data-trm-approve]"
            ).forEach(button => {

                button.disabled = !workerPostingEnabled;

            });

            status.textContent =
                "Worker · " +
                String(
                    data.state || "unknown"
                ).replaceAll("_", " ");

            status.className =
                "trm-badge " +
                (
                    data.state === "login_failed"
                        ? "warn"
                        : "good"
                );

            $("trmWorkerInfo").textContent =
                data.posting_enabled
                    ? "Live posting enabled"
                    : "Review only · Live posting disabled";

        } catch (error) {

            if (
                !status.isConnected ||
                seq !== workerSeq
            ) {
                return;
            }

            snapshot = null;

            progress();

            status.textContent =
                "Worker status unavailable";

            status.className = "trm-badge warn";

            $("trmWorkerInfo").textContent =
                "Could not refresh worker status. " +
                error.message;

        }

    }

    // ======================================================
    // REFRESH INVOICE JOBS
    // ======================================================

    async function refreshJobs() {

        const seq = ++jobSeq;

        const jobContainer = $("trmJobs");

        if (!jobContainer) {
            return;
        }

        try {

            sessionOK();

            const { data, error } = await db()

                .from("spms_trm_invoice_jobs")

                .select(
                    "id," +
                    "payment_id," +
                    "requested_by," +
                    "status," +
                    "status_message," +
                    "request_payload," +
                    "preview," +
                    "result," +
                    "invoice_number," +
                    "created_at," +
                    "updated_at"
                )

                .order(
                    "created_at",
                    {
                        ascending: false
                    }
                )

                .limit(100);

            if (error) {

                throw Error(error.message);

            }

            if (
                !jobContainer.isConnected ||
                seq !== jobSeq
            ) {
                return;
            }

            // Preserve expanded invoice previews.

            const openJobs = new Set(

                Array.from(

                    jobContainer.querySelectorAll(
                        "details[open]"
                    ),

                    details =>
                        details.parentElement.dataset.job

                )

            );

            jobs = data || [];

            refreshed = new Date();

            progress();

            jobContainer.replaceChildren();

            if (!data?.length) {

                jobContainer.innerHTML = `

                    <p class="empty">

                        No trade invoice requests yet.

                    </p>

                `;

                return;

            }

            // ==================================================
            // DISPLAY EACH JOB
            // ==================================================

            for (const job of data) {

                const payment =
                    job.request_payload || {};

                const preview =
                    job.preview || job.result;

                const box = document.createElement(
                    "div"
                );

                box.className = "trm-job";

                box.dataset.job = job.id;

                const statusClass =

                    job.status === "created" ||
                    job.status === "awaiting_approval"

                        ? "good"

                        : [
                            "failed",
                            "needs_review",
                            "unknown"
                        ].includes(job.status)

                            ? "warn"

                            : "";

                box.innerHTML = `

                    <div class="trm-panel-head">

                        <div>

                            <b>

                                ${
                                    esc(
                                        payment.reference ||
                                        "Trade invoice request"
                                    )
                                }

                            </b>

                            <div class="muted">

                                ${esc(payment.company || "")}

                                ·

                                ${esc(payment.supplier || "")}

                                ·

                                ${esc(payment.currency || "")}

                                ${
                                    esc(
                                        E.fmt(
                                            Number(
                                                payment.requestedAmount ||
                                                0
                                            )
                                        )
                                    )
                                }

                                ·

                                ${esc(pkt(job.created_at))} PKT

                            </div>

                        </div>

                        <span class="trm-badge ${statusClass}">

                            ${esc(badgeStatus(job.status))}

                        </span>

                    </div>

                    <p class="muted">

                        ${esc(job.status_message || "")}

                        ${
                            job.invoice_number
                                ? " · Invoice " +
                                  esc(job.invoice_number)
                                : ""
                        }

                    </p>

                `;

                // ==============================================
                // TRM FOLDER MATCHING PREVIEW
                // ==============================================

                if (
                    preview?.folders &&
                    Array.isArray(preview.folders)
                ) {

                    const details =
                        document.createElement("details");

                    details.innerHTML = `

                        <summary>

                            Review closing combinations

                            ·

                            Target ${esc(E.gbp(preview.total))}

                        </summary>

                        <div class="table-wrap">

                            <table>

                                <thead>

                                    <tr>

                                        <th>Folder</th>

                                        <th>GBP target</th>

                                        <th>Match</th>

                                        <th>
                                            Selected closing amounts /
                                            service / reference
                                        </th>

                                    </tr>

                                </thead>

                                <tbody>

                                    ${
                                        preview.folders.map(
                                            folder => `

                                                <tr>

                                                    <td>
                                                        ${esc(folder.folder)}
                                                    </td>

                                                    <td>
                                                        ${
                                                            esc(
                                                                E.gbp(
                                                                    folder.target
                                                                )
                                                            )
                                                        }
                                                    </td>

                                                    <td>
                                                        ${esc(folder.status)}
                                                    </td>

                                                    <td>

                                                        ${
                                                            (
                                                                folder.closings ||
                                                                []
                                                            ).map(
                                                                closing =>
                                                                    esc(
                                                                        E.gbp(
                                                                            closing.amount
                                                                        ) +
                                                                        " · " +
                                                                        (
                                                                            closing.service ||
                                                                            ""
                                                                        ) +
                                                                        " " +
                                                                        (
                                                                            closing.reference ||
                                                                            ""
                                                                        )
                                                                    )
                                                            ).join("<br>") ||
                                                            "—"
                                                        }

                                                    </td>

                                                </tr>

                                            `
                                        ).join("")
                                    }

                                </tbody>

                            </table>

                        </div>

                    `;

                    details.open = openJobs.has(job.id);

                    box.append(details);

                }

                // ==============================================
                // JOB TIMESTAMPS
                // ==============================================

                const stamp =
                    document.createElement("small");

                stamp.textContent =
                    "Submitted " +
                    pkt(job.created_at) +
                    " · Updated " +
                    pkt(job.updated_at) +
                    " PKT";

                box.append(stamp);

                // ==============================================
                // JOB ACTIONS
                // ==============================================

                const action =
                    document.createElement("div");

                action.className = "trm-actions";

                if (context.current.role === "Admin") {

                    // ==========================================
                    // APPROVE INVOICE
                    // ==========================================

                    if (
                        job.status === "awaiting_approval"
                    ) {

                        const button =
                            document.createElement("button");

                        button.type = "button";

                        button.className =
                            "btn btn-primary";

                        button.textContent =
                            "Approve TRM invoice";

                        button.dataset.trmApprove = "1";

                        button.disabled =
                            !workerPostingEnabled;

                        button.title =
                            "Enable posting only after the " +
                            "dry run is verified.";

                        button.onclick = () => run(
                            async () => {

                                if (!workerPostingEnabled) {

                                    throw Error(
                                        "Live posting is disabled."
                                    );

                                }

                                if (!preview) {

                                    throw Error(
                                        "Invoice preview unavailable."
                                    );

                                }

                                const approved = confirm(

                                    "Approve the exact TRM invoice?" +

                                    "\nSupplier: " +
                                    payment.supplier +

                                    "\nReference: " +
                                    payment.reference +

                                    "\nTotal: " +
                                    E.gbp(preview.total) +

                                    "\nReview the closing combinations first."

                                );

                                if (!approved) {
                                    return;
                                }

                                await rpc(

                                    "spms_trm_approve",

                                    {
                                        p_job_id: job.id
                                    }

                                );

                                message(
                                    await scheduledQueueMessage(),
                                    "good"
                                );

                                await refreshJobs();

                                await checkConnection();

                            }
                        );

                        action.append(button);

                    }

                    // ==========================================
                    // REFRESH JOB
                    // ==========================================

                    if (
                        [
                            "queued",
                            "approved"
                        ].includes(job.status)
                    ) {

                        const button =
                            document.createElement("button");

                        button.type = "button";

                        button.className =
                            "btn btn-light";

                        button.textContent =
                            "Refresh status";

                        button.onclick = () => run(
                            async () => {

                                await refreshJobs();

                                await checkConnection();

                            }
                        );

                        action.append(button);

                    }

                    // ==========================================
                    // CANCEL REQUEST
                    // ==========================================

                    if (
                        [
                            "queued",
                            "awaiting_approval",
                            "approved",
                            "needs_review",
                            "failed"
                        ].includes(job.status)
                    ) {

                        const button =
                            document.createElement("button");

                        button.type = "button";

                        button.className =
                            "btn btn-light";

                        button.textContent =
                            "Cancel request";

                        button.onclick = () => run(
                            async () => {

                                const confirmed = confirm(
                                    "Cancel this unposted invoice request?"
                                );

                                if (!confirmed) {
                                    return;
                                }

                                await rpc(

                                    "spms_trm_cancel",

                                    {
                                        p_job_id: job.id
                                    }

                                );

                                message(
                                    "Request cancelled.",
                                    "good"
                                );

                                await refreshJobs();

                            }
                        );

                        action.append(button);

                    }

                }

                // ==============================================
                // UNKNOWN POSTING RESULT
                // ==============================================

                if (job.status === "unknown") {

                    const warning =
                        document.createElement("p");

                    warning.className = "notice";

                    warning.textContent =
                        "Do not submit again. Check actual TRM " +
                        "invoice records and update SPMS manually " +
                        "only after verification.";

                    box.append(warning);

                }

                // ==============================================
                // SUCCESSFUL INVOICE
                // ==============================================

                if (job.status === "created") {

                    const warning =
                        document.createElement("p");

                    warning.className = "notice";

                    warning.textContent =
                        "Verify the invoice in TRM, then update " +
                        "the existing payment status to Trade Invoice.";

                    box.append(warning);

                }

                box.append(action);

                jobContainer.append(box);

            }

        } catch (error) {

            if (
                jobContainer.isConnected &&
                seq === jobSeq
            ) {

                jobs = [];

                refreshed = null;

                progress();

                jobContainer.textContent =
                    "Invoice queue unavailable. " +
                    error.message;

            }

        }

    }

    // ======================================================
    // AUTOMATIC REFRESH EVERY 30 SECONDS
    // ======================================================

    function scheduleJobs() {

        clearInterval(refreshTimer);

        refreshTimer = setInterval(() => {

            if (!$("trmJobs")) {

                clearInterval(refreshTimer);

                return;

            }

            if (!document.hidden) {

                refreshJobs();

                checkConnection();

            }

        }, REFRESH_INTERVAL);

    }

    // ======================================================
    // RENDER TRADE INVOICE PAGE
    // ======================================================

    function render(rootEl, ctx) {

        jobs = [];

        snapshot = null;

        refreshed = null;

        context = ctx;

        if (ctx.current.role !== "Admin") {

            rootEl.textContent =
                "Only Admin users may request trade invoices.";

            return;

        }

        sessionOK();

        const paid = ctx.requests.filter(
            request => request.status === "Paid"
        );

        if (
            !paid.some(
                request => request.id === selectedId
            )
        ) {

            selectedId = "";

        }

        const carried = draft(
            ctx.current.id,
            true
        );

        // ==================================================
        // PAGE HTML
        // ==================================================

        rootEl.innerHTML = `

            <div class="page-head">

                <div>

                    <h1>Trade Invoices</h1>

                    <p>
                        Prepare a verified supplier payment
                        for the scheduled GitHub Python TRM worker.
                    </p>

                </div>

                <span
                    class="trm-badge"
                    id="trmConnectionStatus"
                >
                    Checking GitHub worker…
                </span>

            </div>

            <div
                class="trm-notice"
                id="trmRequestMessage"
                hidden
                role="status"
            ></div>

            <!-- INVOICE PROGRESS -->

            <section class="trm-panel">

                <div class="trm-panel-head">

                    <h2>Invoice progress</h2>

                    <button
                        type="button"
                        class="btn btn-light btn-small"
                        id="trmRefreshJobs"
                    >
                        Refresh status & requests
                    </button>

                </div>

                <p
                    id="trmWorkerInfo"
                    class="muted"
                >
                    Checking backend…
                </p>

                <div
                    id="trmProgress"
                    aria-live="polite"
                ></div>

            </section>

            <!-- PAYMENT REQUEST -->

            <section class="trm-panel">

                <div class="trm-panel-head">

                    <h2>Payment request</h2>

                    <button
                        type="button"
                        class="btn btn-light btn-small"
                        id="trmCheckConnection"
                    >
                        Check connection
                    </button>

                </div>

                <div class="field">

                    <label>
                        Paid payment request *
                    </label>

                    <select id="trmPaymentSelect">

                        <option value="">
                            Select a paid payment request
                        </option>

                        ${
                            paid.map(request => `

                                <option
                                    value="${esc(request.id)}"
                                    ${
                                        request.id === selectedId
                                            ? "selected"
                                            : ""
                                    }
                                >

                                    ${esc(request.paymentName)}

                                    ·

                                    ${esc(request.company)}

                                    ·

                                    ${esc(request.currency)}

                                    ${esc(request.amount)}

                                </option>

                            `).join("")
                        }

                    </select>

                </div>

                <div
                    id="trmRequestDetails"
                    class="trm-details"
                ></div>

                <div class="form-grid">

                    <div class="field">

                        <label>
                            TRM supplier (exact name) *
                        </label>

                        <input
                            id="trmSupplier"
                            placeholder="HIJAZ WAY TRANSPORT"
                        >

                    </div>

                    <div class="field">

                        <label>
                            Invoice reference / payment heading *
                        </label>

                        <input
                            id="trmReference"
                            placeholder="Hijaz Way Transport Pmt 12"
                        >

                    </div>

                    <div class="field">

                        <label>Currency</label>

                        <input
                            id="trmCurrency"
                            readonly
                        >

                    </div>

                    <div class="field">

                        <label>Post date *</label>

                        <input
                            type="date"
                            id="trmPostDate"
                            value="${dateLocal()}"
                        >

                    </div>

                    <div class="field">

                        <label>TRM branch (optional)</label>

                        <input
                            id="trmBranch"
                            placeholder="Exact TRM branch"
                        >

                    </div>

                    <label class="trm-check">

                        <input
                            type="checkbox"
                            id="trmNormalize"
                            checked
                        >

                        Treat TL123456 as folder 123456

                    </label>

                </div>

            </section>

            <!-- BANK STATEMENT -->

            <section class="trm-panel">

                <div class="trm-panel-head">

                    <h2>Bank statement</h2>

                </div>

                <div class="form-grid">

                    <div class="field">

                        <label>
                            Bank statement description *
                        </label>

                        <textarea
                            id="trmBankDescription"
                            rows="3"
                            placeholder="Paste bank payment description"
                        ></textarea>

                    </div>

                    <div class="field">

                        <label>
                            Actual GBP principal debit (£) *
                        </label>

                        <input
                            id="trmBankDebit"
                            inputmode="decimal"
                            placeholder="0.00"
                        >

                        <small>
                            Check the actual bank debit.
                        </small>

                    </div>

                    <div class="field">

                        <label>
                            Separate charges statement description
                        </label>

                        <textarea
                            id="trmChargesDescription"
                            rows="3"
                        ></textarea>

                    </div>

                    <div class="field">

                        <label>
                            Separate GBP charges (£)
                        </label>

                        <input
                            id="trmCharges"
                            inputmode="decimal"
                            value="0.00"
                        >

                        <small>
                            Enter zero if charges are already
                            included in the debit.
                        </small>

                    </div>

                </div>

                <div class="notice">

                    GBP payments use the sheet total.
                    Foreign currency payments allocate the
                    actual GBP bank debit plus separate charges.
                    Verify the source amount and bank descriptions
                    before requesting an invoice.

                </div>

            </section>

            <!-- INVOICE FOLDER DETAILS -->

            <section class="trm-panel">

                <div class="trm-panel-head">

                    <h2>Invoice details / folder lines</h2>

                    <span
                        id="trmLineCount"
                        class="trm-badge"
                    >
                        0 rows
                    </span>

                </div>

                <p class="muted">

                    Import the Excel payment chunk with FOLDER
                    or PROFILE # and TOTAL COST / TOTAL AMOUNT
                    headers. You can also select rows from
                    Daily Supplier Sheet.

                </p>

                <div class="field">

                    <label>Upload Excel or CSV</label>

                    <input
                        id="trmFile"
                        type="file"
                        accept=".xlsx,.csv,.tsv,.txt"
                    >

                </div>

                <div class="form-grid">

                    <div
                        class="field"
                        id="trmSheetWrap"
                        hidden
                    >

                        <label>Worksheet</label>

                        <select id="trmSheet"></select>

                    </div>

                    <div
                        class="field"
                        id="trmBlockWrap"
                        hidden
                    >

                        <label>Payment chunk</label>

                        <select id="trmBlock"></select>

                    </div>

                </div>

                <div class="field">

                    <label>Or paste Excel rows</label>

                    <textarea
                        id="trmPaste"
                        rows="6"
                        placeholder="FOLDER&#9;TOTAL COST&#10;123456&#9;100.00"
                    ></textarea>

                </div>

                <div class="trm-actions">

                    <button
                        type="button"
                        class="btn btn-light"
                        id="trmImportPaste"
                    >
                        Import pasted lines
                    </button>

                    <button
                        type="button"
                        class="btn btn-light"
                        id="trmClearLines"
                    >
                        Clear lines
                    </button>

                    <a
                        href="daily-supplier-sheet.html"
                        class="btn btn-light trm-link"
                    >
                        Daily Supplier Sheet
                    </a>

                </div>

                <div
                    id="trmImportNote"
                    class="muted trm-import-note"
                ></div>

                <div
                    id="trmLines"
                    class="table-wrap"
                >

                    <p class="empty">

                        No folder lines imported.

                    </p>

                </div>

            </section>

            <!-- REQUEST TRADE INVOICE -->

            <section class="trm-panel">

                <div class="trm-panel-head">

                    <h2>Request trade invoice</h2>

                </div>

                <div
                    id="trmPreview"
                    class="trm-details"
                ></div>

                <label class="trm-check">

                    <input
                        type="checkbox"
                        id="trmReviewConfirmed"
                    >

                    I verified the supplier, folder lines,
                    currency and actual bank deduction.

                </label>

                <div class="trm-actions">

                    <button
                        type="button"
                        class="btn btn-light"
                        id="trmValidate"
                    >
                        Validate & preview
                    </button>

                    <button
                        type="button"
                        class="btn btn-primary"
                        id="trmSend"
                    >
                        Request Trade Invoice
                    </button>

                    <button
                        type="button"
                        class="btn btn-light"
                        id="trmDownload"
                    >
                        Download request file
                    </button>

                </div>

                <p class="muted">

                    The request enters the Supabase queue.
                    The scheduled GitHub Python worker scans
                    TRM and returns closing combinations for review.

                    Review-only mode blocks approval until
                    posting is enabled.

                    SPMS payment status remains Paid until
                    you verify invoice creation and update it yourself.

                </p>

            </section>

            <!-- INVOICE REQUEST HISTORY -->

            <section class="trm-panel">

                <div class="trm-panel-head">

                    <h2>Trade invoice request history</h2>

                </div>

                <div id="trmJobs">

                    Loading requests…

                </div>

            </section>

        `;

        // ==================================================
        // NO PAID PAYMENTS
        // ==================================================

        if (!paid.length) {

            message(

                "No Paid payment requests are available. " +
                "Record the payment and change its status " +
                "to Paid first.",

                "warn"

            );

        }

        // ==================================================
        // PAYMENT SELECTION
        // ==================================================

        $("trmPaymentSelect").onchange = () => {

            selectedId = val("trmPaymentSelect");

            prefill();

            $("trmReviewConfirmed").checked = false;

            clearPreview();

        };

        // ==================================================
        // CONNECTION BUTTON
        // ==================================================

        $("trmCheckConnection").onclick =
            checkConnection;

        // ==================================================
        // MANUAL REFRESH
        // ==================================================

        $("trmRefreshJobs").onclick = () => {

            checkConnection();

            refreshJobs();

        };

        // ==================================================
        // IMPORT PASTED DATA
        // ==================================================

        $("trmImportPaste").onclick = () => run(
            () => {

                importRows(
                    E.parseDelimited(
                        $("trmPaste").value
                    )
                );

            }
        );

        // ==================================================
        // CLEAR IMPORTED LINES
        // ==================================================

        $("trmClearLines").onclick = () => {

            imported = null;
            workbook = null;
            rawRows = null;
            blocks = [];
            sourceNote = "";

            $("trmFile").value = "";

            $("trmPaste").value = "";

            $("trmSheetWrap").hidden = true;

            $("trmBlockWrap").hidden = true;

            renderLines();

        };

        // ==================================================
        // FILE UPLOAD
        // ==================================================

        $("trmFile").onchange = () => run(
            async () => {

                const file = $("trmFile").files[0];

                if (!file) {
                    return;
                }

                imported = null;

                renderLines();

                workbook = null;

                $("trmSheetWrap").hidden = true;

                if (/\.xlsx$/i.test(file.name)) {

                    workbook = await XlsxReader.open(
                        file
                    );

                    $("trmSheet").replaceChildren(

                        ...workbook.sheets.map(
                            (name, index) =>
                                new Option(
                                    name,
                                    String(index)
                                )
                        )

                    );

                    $("trmSheetWrap").hidden = false;

                    importRows(
                        await workbook.readSheet(0)
                    );

                } else {

                    if (file.size > 20 * 1024 * 1024) {

                        throw Error("File too large");

                    }

                    importRows(

                        E.parseDelimited(
                            await file.text()
                        )

                    );

                }

            }
        );

        // ==================================================
        // WORKSHEET CHANGE
        // ==================================================

        $("trmSheet").onchange = () => run(
            async () => {

                importRows(

                    await workbook.readSheet(
                        Number(val("trmSheet"))
                    )

                );

            }
        );

        // ==================================================
        // PAYMENT CHUNK CHANGE
        // ==================================================

        $("trmBlock").onchange = () => run(
            () => {

                importBlock(
                    Number(val("trmBlock"))
                );

            }
        );

        // ==================================================
        // VALIDATE AND PREVIEW
        // ==================================================

        $("trmValidate").onclick = () => run(
            () => {

                const request = payload(false);

                showPreview(request);

                message(

                    "Amount and folder totals validated. " +
                    "Check the invoice request details.",

                    "good"

                );

            }
        );

        // ==================================================
        // SUBMIT TRADE INVOICE REQUEST
        // ==================================================

        $("trmSend").onclick = () => run(
            async () => {

                const request = payload(true);

                showPreview(request);

                await rpc(

                    "spms_trm_enqueue",

                    {
                        p_request: request
                    }

                );

                message(

                    "Trade invoice request queued. " +
                    await scheduledQueueMessage(),

                    "good"

                );

                await refreshJobs();

                await checkConnection();

            }
        );

        // ==================================================
        // DOWNLOAD REQUEST JSON
        // ==================================================

        $("trmDownload").onclick = () => run(
            () => {

                const request = payload(true);

                showPreview(request);

                download(request);

                message(

                    "Validated request file downloaded " +
                    "for your records. No job was queued.",

                    "good"

                );

            }
        );

        // ==================================================
        // RESET CONFIRMATION WHEN DETAILS CHANGE
        // ==================================================

        for (const id of [

            "trmSupplier",
            "trmReference",
            "trmPostDate",
            "trmBranch",
            "trmNormalize",
            "trmBankDescription",
            "trmBankDebit",
            "trmChargesDescription",
            "trmCharges"

        ]) {

            $(id).addEventListener(
                "input",
                () => {

                    $("trmReviewConfirmed").checked = false;

                    clearPreview();

                }
            );

        }

        // ==================================================
        // INITIALIZE PAGE
        // ==================================================

        prefill();

        if (imported) {

            renderLines();

        }

        if (carried) {

            run(() => loadDaily(carried));

        }

        checkConnection();

        refreshJobs();

        scheduleJobs();

    }

    // ======================================================
    // PREFILL PAYMENT DETAILS
    // ======================================================

    function prefill() {

        const request = selectedRequest();

        $("trmRequestDetails").innerHTML = request

            ? `

                <div>

                    <small>Company</small>

                    <b>${esc(request.company)}</b>

                </div>

                <div>

                    <small>Vendor</small>

                    <b>${esc(request.vendor)}</b>

                </div>

                <div>

                    <small>Request amount</small>

                    <b>
                        ${esc(request.currency)}
                        ${esc(request.amount)}
                    </b>

                </div>

                <div>

                    <small>Recorded settled amount</small>

                    <b>

                        ${
                            request.settled === ""
                                ? "—"
                                : esc(request.currency) +
                                  " " +
                                  esc(request.settled)
                        }

                    </b>

                </div>

                <div>

                    <small>Status</small>

                    <b>Paid</b>

                </div>

            `

            : `

                <span class="muted">

                    Select a paid payment request
                    to prefill its details.

                </span>

            `;

        $("trmSupplier").value =
            request?.vendor || "";

        $("trmReference").value =
            request?.paymentName || "";

        $("trmCurrency").value =
            request?.currency || "";

        $("trmBankDescription").value =
            request?.statement || "";

        $("trmBankDebit").value =
            request?.currency === "GBP"
                ? String(request.amount)
                : "";

        $("trmCharges").value = "0.00";

        $("trmChargesDescription").value = "";

        if (imported?.reference) {

            $("trmReference").value =
                imported.reference;

        }

    }

    // ======================================================
    // CLEAR PREVIEW
    // ======================================================

    function clearPreview() {

        $("trmPreview").replaceChildren();

        $("trmPreview").textContent =
            "Validate to preview the amount and folder targets.";

    }

    // ======================================================
    // RENDER IMPORTED FOLDER LINES
    // ======================================================

    function renderLines() {

        $("trmReviewConfirmed").checked = false;

        clearPreview();

        if (!imported) {

            $("trmLineCount").textContent =
                "0 rows";

            $("trmLines").innerHTML = `

                <p class="empty">

                    No folder lines imported.

                </p>

            `;

            $("trmImportNote").textContent = "";

            return;

        }

        $("trmLineCount").textContent =
            imported.lines.length + " rows";

        const sum = imported.lines.reduce(
            (total, line) => total + line.amount,
            0
        );

        $("trmImportNote").textContent =

            (
                sourceNote
                    ? sourceNote + " · "
                    : ""
            ) +

            "Source total: " +

            E.fmt(sum) +

            (
                imported.currency
                    ? " " + imported.currency
                    : " (verify currency)"
            ) +

            (
                imported.warnings?.length
                    ? " · " +
                      imported.warnings.length +
                      " non-Closed remarks require review"
                    : ""
            );

        $("trmLines").innerHTML = `

            <table>

                <thead>

                    <tr>

                        <th>Row</th>

                        <th>Folder</th>

                        <th>Supplier invoice</th>

                        <th>Service</th>

                        <th>Total amount</th>

                        <th>Remarks</th>

                    </tr>

                </thead>

                <tbody>

                    ${
                        imported.lines.map(line => `

                            <tr>

                                <td>
                                    ${esc(line.row)}
                                </td>

                                <td>
                                    ${esc(line.folder)}
                                </td>

                                <td>
                                    ${esc(line.invoice)}
                                </td>

                                <td>
                                    ${esc(line.service)}
                                </td>

                                <td>
                                    ${esc(E.fmt(line.amount))}
                                </td>

                                <td>
                                    ${esc(line.remarks)}
                                </td>

                            </tr>

                        `).join("")
                    }

                </tbody>

            </table>

        `;

    }

    // ======================================================
    // IMPORT EXCEL OR CSV ROWS
    // ======================================================

    function importRows(rows) {

        imported = null;

        renderLines();

        rawRows = rows;

        blocks = E.paymentBlocks(rows);

        if (!blocks.length) {

            throw Error(
                "No FOLDER / PROFILE # and amount header found."
            );

        }

        $("trmBlockWrap").hidden =
            blocks.length < 2;

        $("trmBlock").replaceChildren(

            ...blocks.map(
                (block, index) =>

                    new Option(

                        block.heading +
                        " · row " +
                        (block.header + 1),

                        String(index)

                    )
            )

        );

        importBlock(0);

    }

    // ======================================================
    // IMPORT PAYMENT CHUNK
    // ======================================================

    function importBlock(index) {

        imported = null;

        renderLines();

        const block = blocks[index];

        if (!block) {

            throw Error(
                "Choose a valid payment chunk."
            );

        }

        imported = E.parseSheet(

            rawRows.slice(
                block.start,
                block.end
            )

        );

        imported.lines.forEach(line => {

            line.row += block.start;

        });

        sourceNote = "Imported invoice details";

        if (imported.reference) {

            $("trmReference").value =
                imported.reference;

        }

        renderLines();

        message(

            "Invoice lines imported. Review the currency " +
            "and payment totals.",

            "good"

        );

    }

    // ======================================================
    // DAILY SUPPLIER SHEET INTEGRATION
    // ======================================================

    function loadDaily(data) {

        imported = null;

        renderLines();

        if (!data.rows.length) {

            throw Error(
                "No Daily Supplier Sheet rows selected."
            );

        }

        const suppliers = [

            ...new Set(

                data.rows.map(
                    row =>
                        String(
                            row.supplier || ""
                        ).trim()
                ).filter(Boolean)

            )

        ];

        if (suppliers.length > 1) {

            throw Error(

                "Select Daily Supplier Sheet records " +
                "for one supplier per invoice request."

            );

        }

        const rows = data.rows.map(
            (row, index) => ({

                row: index + 1,

                folder: String(row.folder || ""),

                amount: E.money(row.amount),

                sheetGBP: null,

                invoice: "",

                service: "",

                remarks: ""

            })
        );

        rows.forEach(row => {

            E.folder(row.folder);

            if (row.amount <= 0) {

                throw Error(

                    "Daily Supplier Sheet contains " +
                    "a non-positive amount."

                );

            }

        });

        imported = {

            lines: rows,

            currency: "",

            reference: "",

            warnings: []

        };

        sourceNote =

            "Daily Supplier Sheet selection" +

            (
                suppliers.length
                    ? " · suppliers: " +
                      suppliers.join(", ")
                    : ""
            );

        renderLines();

        message(

            "Selected Daily Supplier Sheet rows imported. " +
            "Choose the paid payment and confirm their currency.",

            "good"

        );

    }

    // ======================================================
    // CREATE AND VALIDATE REQUEST PAYLOAD
    // ======================================================

    function payload(requireConfirm) {

        sessionOK();

        const request = selectedRequest();

        if (!request) {

            throw Error(

                "Select an existing Paid payment request."

            );

        }

        if (!imported) {

            throw Error(

                "Import invoice folder lines first."

            );

        }

        if (

            imported.currency &&

            imported.currency !== request.currency

        ) {

            throw Error(

                "The Excel currency differs from " +
                "the selected payment currency."

            );

        }

        if (

            requireConfirm &&

            !$("trmReviewConfirmed").checked

        ) {

            throw Error(

                "Confirm that you reviewed the payment details."

            );

        }

        return P.validate({

            version: 1,

            source: "SPMS",

            paymentId: request.id,

            company: request.company,

            vendor: request.vendor,

            reference: val("trmReference"),

            supplier: val("trmSupplier"),

            currency: request.currency,

            date: val("trmPostDate"),

            branch: val("trmBranch"),

            requestedAmount: E.money(
                String(request.amount)
            ),

            bankDebit: E.money(
                val("trmBankDebit")
            ),

            charges: E.money(

                val("trmCharges"),

                {
                    blank: true
                }

            ),

            bankDescription: val(
                "trmBankDescription"
            ),

            chargesDescription: val(
                "trmChargesDescription"
            ),

            stripTL: $("trmNormalize").checked,

            lines: imported.lines

        });

    }

    // ======================================================
    // SHOW PAYMENT PREVIEW
    // ======================================================

    function showPreview(request) {

        const plan = E.prepare(
            request.lines,
            request
        );

        $("trmPreview").innerHTML = `

            <div>

                <small>Source payment</small>

                <b>

                    ${esc(request.currency)}

                    ${esc(E.fmt(request.requestedAmount))}

                </b>

            </div>

            <div>

                <small>Bank total</small>

                <b>

                    ${esc(E.gbp(plan.bankTotal))}

                </b>

            </div>

            <div>

                <small>Trade invoice target</small>

                <b>

                    ${esc(E.gbp(plan.target))}

                </b>

            </div>

            <div>

                <small>Folder groups</small>

                <b>

                    ${plan.folders.length}

                </b>

            </div>

            <div>

                <small>Reference</small>

                <b>

                    ${esc(request.reference)}

                </b>

            </div>

            <div>

                <small>Supplier</small>

                <b>

                    ${esc(request.supplier)}

                </b>

            </div>

        `;

    }

    // ======================================================
    // DOWNLOAD REQUEST AS JSON
    // ======================================================

    function download(request) {

        const blob = new Blob(

            [
                JSON.stringify(
                    request,
                    null,
                    2
                )
            ],

            {
                type: "application/json"
            }

        );

        const url = URL.createObjectURL(blob);

        const anchor = document.createElement("a");

        anchor.href = url;

        anchor.download =

            request.reference.replace(
                /[^a-z0-9 -]/gi,
                "_"
            ).slice(0, 70) +

            "-TRM-request.json";

        anchor.click();

        setTimeout(
            () => URL.revokeObjectURL(url),
            1000
        );

    }

    // ======================================================
    // SAFE ACTION EXECUTION
    // ======================================================

    async function run(fn) {

        if (requestBusy) {
            return;
        }

        requestBusy = true;

        const buttons = [

            "trmSend",
            "trmDownload",
            "trmValidate"

        ].map($);

        buttons.forEach(button => {

            if (button) {

                button.disabled = true;

            }

        });

        try {

            await fn();

        } catch (error) {

            message(

                error.message || String(error),

                "error"

            );

        } finally {

            requestBusy = false;

            buttons.forEach(button => {

                if (button) {

                    button.disabled = false;

                }

            });

        }

    }

    // ======================================================
    // PUBLIC MODULE API
    // EXISTING APP.JS COMPATIBILITY
    // ======================================================

    root.SPMSTrade = {

        render,

        select: id => {

            selectedId = id;

            imported = null;

            sourceNote = "";

        },

        hasDraft: userId => {

            return !!draft(userId);

        },

        reset

    };

})(globalThis);

/*
============================================================
END OF SPMS TRADE INVOICE MODULE
============================================================
*/
