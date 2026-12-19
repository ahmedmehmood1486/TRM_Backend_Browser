
// =====================================================
// SUPPLIER PAYMENT MANAGEMENT SYSTEM (SPMS)
// Updated: 13 December 2026
// Fixed 24-Hour Session Expiration
// Filter Preservation Update
// =====================================================

const VENDORS = [
    'Times Travel',
    'Travixum Ltd',
    'Brightsun Travel',
    'Matchless USA',
    'Matchless Canada'
];

const STATUSES = [
    'Working',
    'Awaiting Loss Approval',
    'Email Sent for Payment',
    'Paid',
    'Trade Invoice',
    'TRM Reconciled',
    'Cancel Payment Request'
];

const SETTLEMENT_STATUSES = [
    'Paid',
    'Trade Invoice',
    'TRM Reconciled'
];

let requests = [];
let users = [];
let current = null;
let page = 'dashboard';


// =====================================================
// 24-HOUR SESSION SETTINGS
// =====================================================

const SESSION_DURATION = 24 * 60 * 60 * 1000;

const SESSION_EXPIRY_KEY = 'spms_session_expiry';

let sessionTimer = null;
let logoutInProgress = false;


// Create a new session deadline after successful login.

function createSessionExpiry(userId) {

    localStorage.setItem(
        SESSION_EXPIRY_KEY,
        JSON.stringify({
            userId,
            expiresAt: Date.now() + SESSION_DURATION
        })
    );
}


// Retrieve the existing session deadline.

function sessionExpiry(userId) {

    try {

        const saved = JSON.parse(
            localStorage.getItem(SESSION_EXPIRY_KEY)
        );

        return saved?.userId === userId &&
            Number.isFinite(saved.expiresAt)
                ? saved.expiresAt
                : 0;

    } catch {

        return 0;
    }
}


// Check whether the session has expired.

function isSessionExpired(userId) {

    return Date.now() >= sessionExpiry(userId);
}


// Remove the session deadline.

function clearSessionExpiry() {

    clearTimeout(sessionTimer);

    sessionTimer = null;

    localStorage.removeItem(SESSION_EXPIRY_KEY);
}


// Start or resume the existing countdown.

function startSessionTimer() {

    clearTimeout(sessionTimer);

    if (!current || logoutInProgress) return;

    const remaining =
        sessionExpiry(current.id) - Date.now();

    if (remaining <= 0) {

        void logout(true);

        return;
    }

    sessionTimer = setTimeout(
        startSessionTimer,
        remaining
    );
}


// Check session before performing protected actions.

function requireSession() {

    if (!current || logoutInProgress) return false;

    if (isSessionExpired(current.id)) {

        void logout(true);

        return false;
    }

    return true;
}


// Check session when returning to the browser.

window.addEventListener(
    'focus',
    startSessionTimer
);


document.addEventListener(
    'visibilitychange',
    () => {

        if (!document.hidden) {

            startSessionTimer();
        }
    }
);


// Synchronize logout across browser tabs.

window.addEventListener('storage', event => {

    if (
        event.key !== SESSION_EXPIRY_KEY &&
        event.key !== null
    ) return;

    if (!current) return;

    if (!event.newValue) {

        resetApp();

    } else {

        startSessionTimer();
    }
});


// =====================================================
// HELPER FUNCTIONS
// =====================================================

const db = () => window.spmsSupabase;

const today = () =>
    new Date().toISOString().slice(0, 10);


const esc = s => String(s ?? '').replace(
    /[&<>"']/g,
    c => ({
        '&': '&amp;',
        '<': '&lt;',
        '>': '&gt;',
        '"': '&quot;',
        "'": '&#39;'
    }[c])
);


const money = (n, c) => {

    try {

        return new Intl.NumberFormat('en-US', {

            style: 'currency',
            currency: c || 'USD'

        }).format(Number(n) || 0);

    } catch {

        return `${c || ''} ${Number(n) || 0}`;
    }
};


const slug = s => String(s || '')
    .toLowerCase()
    .replaceAll(' ', '-');


const statusTag = s =>
    `<span class="status ${slug(s)}">${esc(s)}</span>`;


const active = r =>

    r.status !== 'TRM Reconciled' &&
    r.status !== 'Cancel Payment Request';


const notifyError = message =>

    alert(message || 'An unexpected error occurred.');


const setBusy = (
    button,
    busy,
    label = 'Please wait...'
) => {

    if (!button) return;

    if (busy) {

        button.dataset.originalText =
            button.textContent;

        button.disabled = true;

        button.textContent = label;

    } else {

        button.disabled = false;

        button.textContent =
            button.dataset.originalText ||
            button.textContent;
    }
};


// =====================================================
// DATABASE MAPPING
// =====================================================

function fromDb(row) {

    return {

        id: row.id,

        date: row.request_date,

        company: row.company,

        paymentName: row.payment_name,

        vendor: row.vendor,

        currency: row.currency,

        amount: Number(row.amount),

        status: row.status,

        settled: row.settled_amount == null
            ? ''
            : Number(row.settled_amount),

        bank: row.bank_name || '',

        statement: row.bank_statement_line || '',

        createdBy: row.created_by,

        updatedBy: row.updated_by
    };
}


function toDb(d) {

    return {

        request_date: d.date,

        company: d.company.trim(),

        payment_name: d.paymentName.trim(),

        vendor: d.vendor,

        currency: d.currency,

        amount: Number(d.amount),

        status: d.status,

        settled_amount:
            SETTLEMENT_STATUSES.includes(d.status) &&
            d.settled !== ''
                ? Number(d.settled)
                : null,

        bank_name:
            SETTLEMENT_STATUSES.includes(d.status)
                ? (d.bank || '').trim() || null
                : null,

        bank_statement_line:
            SETTLEMENT_STATUSES.includes(d.status)
                ? (d.statement || '').trim() || null
                : null,

        updated_by: current.id
    };
}


// =====================================================
// LOAD USER PROFILE
// =====================================================

async function loadProfile(user) {

    const { data, error } = await db()

        .from('spms_users')

        .select(
            'id,full_name,email,role,is_active'
        )

        .eq('id', user.id)

        .maybeSingle();


    if (error) throw error;


    if (!data) {

        throw new Error(
            'Your login exists, but your SPMS user profile was not found. Contact an administrator.'
        );
    }


    if (!data.is_active) {

        throw new Error(
            'Your SPMS account is inactive. Contact an administrator.'
        );
    }


    if (!['Admin', 'User'].includes(data.role)) {

        throw new Error(
            'Your SPMS profile has an invalid role.'
        );
    }


    return {

        id: data.id,

        name: data.full_name || data.email,

        email: data.email,

        role: data.role,

        is_active: data.is_active
    };
}


// =====================================================
// LOAD PAYMENT REQUESTS
// =====================================================

async function loadRequests() {

    const { data, error } = await db()

        .from('spms_payment_requests')

        .select(`
            id,
            request_date,
            company,
            payment_name,
            vendor,
            currency,
            amount,
            settled_amount,
            status,
            bank_name,
            bank_statement_line,
            created_by,
            updated_by
        `)

        .order('request_date', {
            ascending: false
        })

        .order('created_at', {
            ascending: false
        });


    if (error) throw error;

    requests = (data || []).map(fromDb);
}


// =====================================================
// START APPLICATION
// =====================================================

async function startApp(user) {

    current = await loadProfile(user);

    await loadRequests();

    if (!requireSession()) return;

    showApp();

    startSessionTimer();
}


// =====================================================
// LOGIN
// =====================================================

document.getElementById('loginForm')
    .addEventListener('submit', async e => {

        e.preventDefault();

        const button =
            e.submitter ||
            e.target.querySelector(
                'button[type="submit"]'
            );

        setBusy(button, true, 'Signing in...');

        try {

            const email = document
                .getElementById('loginEmail')
                .value.trim();

            const password = document
                .getElementById('loginPassword')
                .value;


            const { data, error } = await db()

                .auth.signInWithPassword({

                    email,
                    password

                });


            if (error) throw error;


            try {

                // Create a fresh 24-hour session.

                createSessionExpiry(data.user.id);

                await startApp(data.user);

            } catch (profileError) {

                clearSessionExpiry();

                resetApp();

                await db().auth.signOut({
                    scope: 'local'
                });

                throw profileError;
            }

        } catch (err) {

            notifyError(err.message);

        } finally {

            setBusy(button, false);
        }
    });


// =====================================================
// RESTORE EXISTING LOGIN SESSION
// =====================================================

async function restoreSession() {

    try {

        const { data, error } =
            await db().auth.getSession();

        if (error) throw error;


        if (data.session?.user) {

            // Never create a new expiry on page refresh.

            if (isSessionExpired(data.session.user.id)) {

                await logout(true);

                return;
            }

            await startApp(data.session.user);
        }

    } catch (err) {

        console.error(
            'Session restore failed:',
            err
        );

        resetApp();
    }
}


// =====================================================
// RESET APPLICATION AFTER LOGOUT
// =====================================================

function resetApp() {

    clearTimeout(sessionTimer);

    sessionTimer = null;

    current = null;

    SPMSTrade.reset();

    requests = [];

    users = [];

    document.getElementById('pageContent')
        .innerHTML = '';

    document.getElementById('modalRoot')
        .innerHTML = '';

    document.getElementById('appView')
        .classList.add('hidden');

    document.getElementById('loginView')
        .classList.remove('hidden');

    document.getElementById('loginPassword')
        .value = '';
}


// =====================================================
// MANUAL AND AUTOMATIC LOGOUT
// =====================================================

async function logout(expired = false) {

    if (logoutInProgress) return;

    logoutInProgress = true;

    clearSessionExpiry();

    resetApp();


    const loginButton = document.querySelector(
        '#loginForm button[type="submit"]'
    );

    if (loginButton) {

        loginButton.disabled = true;
    }


    try {

        const { error } = await db()

            .auth.signOut({
                scope: 'local'
            });


        if (error) throw error;

    } catch (err) {

        console.error(
            'Logout failed:',
            err
        );

        notifyError(err.message);

    } finally {

        logoutInProgress = false;

        if (loginButton) {

            loginButton.disabled = false;
        }
    }


    if (expired) {

        alert(
            'Your 24-hour session has expired. ' +
            'Please log in again to continue.'
        );
    }
}


document.getElementById('logoutBtn')
    .onclick = () => logout(false);


// =====================================================
// SHOW APPLICATION
// =====================================================

function showApp() {

    document.getElementById('loginView')
        .classList.add('hidden');

    document.getElementById('appView')
        .classList.remove('hidden');

    document.getElementById('userName')
        .textContent = current.name;

    document.getElementById('userRole')
        .textContent =
            current.role === 'Admin'
                ? 'Administrator'
                : 'Standard User';

    document.getElementById('avatar')
        .textContent =
            (current.name || 'U')[0].toUpperCase();

    document.getElementById('sideRole')
        .textContent = current.role + ' access';

    document.getElementById('usersNav')
        .classList.toggle(
            'hidden',
            current.role !== 'Admin'
        );

    document.querySelector('[data-page="trade"]')?.classList.toggle('hidden', current.role !== 'Admin');
    go(current.role === 'Admin' && SPMSTrade.hasDraft(current.id) ? 'trade' : 'dashboard');
}


// =====================================================
// NAVIGATION
// =====================================================

document.querySelectorAll('.nav button')
    .forEach(b => {

        b.onclick = () => go(b.dataset.page);
    });


function go(p) {

    if (!requireSession()) return;


    if (
        (p === 'users' || p === 'trade') &&
        current?.role !== 'Admin'
    ) return;


    page = p;


    document.querySelectorAll('.nav button')
        .forEach(b => {

            b.classList.toggle(
                'active',
                b.dataset.page === p
            );
        });


    document.getElementById('topTitle')
        .textContent = ({

            dashboard: 'Active Dashboard',

            all: 'All Payment Requests',

            reports: 'Reports',

            trade: 'Trade Invoices',

            users: 'User Management'

        })[p];


    render();
}


function render() {

    if (!requireSession()) return;


    const root = document.getElementById(
        'pageContent'
    );


    if (page === 'dashboard' || page === 'all') {

        renderRequests(root);
    }


    if (page === 'trade') {
        SPMSTrade.render(root, {requests, current, requireSession});
    }

    if (page === 'reports') {

        renderReports(root);
    }


    if (page === 'users') {

        renderUsers(root);
    }
}


// =====================================================
// PAYMENT DASHBOARD
// FILTER PRESERVATION
// =====================================================

function renderRequests(root) {

    // Preserve existing filters before rebuilding HTML.

    const savedFilters = {

        search:
            root.querySelector('#searchRows')
                ?.value ?? '',

        vendor:
            root.querySelector('#vendorFilter')
                ?.value ?? '',

        status:
            root.querySelector('#statusFilter')
                ?.value ?? ''
    };


    const rows = requests.filter(
        r => page === 'all' || active(r)
    );


    const total = rows.length;


    const paid = rows.filter(
        r => r.status === 'Paid'
    ).length;


    const awaiting = rows.filter(
        r => [
            'Working',
            'Awaiting Loss Approval',
            'Email Sent for Payment'
        ].includes(r.status)
    ).length;


    const reconciled = requests.filter(
        r => r.status === 'TRM Reconciled'
    ).length;


    root.innerHTML = `

        <div class="page-head">

            <div>

                <h1>

                    ${
                        page === 'all'
                            ? 'All Payment Requests'
                            : 'Supplier Payment Dashboard'
                    }

                </h1>

                <p>

                    ${
                        page === 'all'
                            ? 'Complete register, including reconciled requests.'
                            : 'Requests requiring action. TRM reconciled items are archived here.'
                    }

                </p>

            </div>


            <button
                class="btn btn-primary"
                id="addRequest">

                ＋ New Payment Request

            </button>

        </div>


        <div class="stats">

            <div class="stat">

                <div class="label">
                    Requests in view
                </div>

                <div class="value">
                    ${total}
                </div>

                <div class="hint">
                    Current register view
                </div>

            </div>


            <div class="stat">

                <div class="label">
                    Paid
                </div>

                <div class="value">
                    ${paid}
                </div>

                <div class="hint">
                    In current view
                </div>

            </div>


            <div class="stat">

                <div class="label">
                    Awaiting action
                </div>

                <div class="value">
                    ${awaiting}
                </div>

                <div class="hint">
                    Working / approval / sent
                </div>

            </div>


            <div class="stat">

                <div class="label">
                    TRM reconciled
                </div>

                <div class="value">
                    ${reconciled}
                </div>

                <div class="hint">
                    All requests
                </div>

            </div>

        </div>


        <div class="toolbar">

            <input
                id="searchRows"
                placeholder="Search company, vendor, payment..."
            >


            <select id="vendorFilter">

                <option value="">
                    All vendors
                </option>

                ${
                    VENDORS.map(v =>
                        `<option>${v}</option>`
                    ).join('')
                }

            </select>


            <select id="statusFilter">

                <option value="">
                    All statuses
                </option>

                ${
                    STATUSES.map(s =>
                        `<option>${s}</option>`
                    ).join('')
                }

            </select>


            <button
                class="btn btn-light btn-small"
                id="refreshRows">

                Refresh

            </button>

        </div>


        <div class="table-wrap">

            <table>

                <thead>

                    <tr>

                        <th>Request Date</th>

                        <th>Company</th>

                        <th>Payment Name</th>

                        <th>Vendor</th>

                        <th>Currency</th>

                        <th>Amount</th>

                        <th>Status</th>

                        <th>Action</th>

                    </tr>

                </thead>

                <tbody id="requestRows"></tbody>

            </table>

        </div>

    `;


    document.getElementById('addRequest')
        .onclick = () => openRequest();


    [
        'searchRows',
        'vendorFilter',
        'statusFilter'

    ].forEach(id => {

        document.getElementById(id)
            .addEventListener(
                'input',
                filterRows
            );

    });


    document.getElementById('refreshRows')
        .onclick = refreshData;


    // Restore previously selected filters.

    document.getElementById('searchRows')
        .value = savedFilters.search;


    document.getElementById('vendorFilter')
        .value = savedFilters.vendor;


    document.getElementById('statusFilter')
        .value = savedFilters.status;


    filterRows();
}


// =====================================================
// FILTER PAYMENT REQUESTS
// =====================================================

function filterRows() {

    const q = document
        .getElementById('searchRows')
        .value.toLowerCase();


    const v = document
        .getElementById('vendorFilter')
        .value;


    const s = document
        .getElementById('statusFilter')
        .value;


    const rows = requests.filter(r =>

        (page === 'all' || active(r)) &&

        (!v || r.vendor === v) &&

        (!s || r.status === s) &&

        [
            r.company,
            r.paymentName,
            r.vendor,
            r.status
        ]
            .join(' ')
            .toLowerCase()
            .includes(q)
    );


    document.getElementById('requestRows')
        .innerHTML = rows.length

        ? rows.map(r => `

            <tr>

                <td>${esc(r.date)}</td>

                <td>
                    <b>${esc(r.company)}</b>
                </td>

                <td>${esc(r.paymentName)}</td>

                <td>${esc(r.vendor)}</td>

                <td>${esc(r.currency)}</td>

                <td class="amount">

                    ${money(r.amount, r.currency)}

                </td>

                <td>${statusTag(r.status)}</td>

                <td>

                    <button
                        class="btn btn-light btn-small"
                        onclick="openRequest('${r.id}')">

                        Edit

                    </button>

                    ${current.role === 'Admin' && r.status === 'Paid' ? `<button class="btn btn-primary btn-small" onclick="requestTradeInvoice('${esc(r.id)}')">Request Trade Invoice</button>` : ''}

                    ${
                        current.role === 'Admin'

                        ? `

                            <button
                                class="btn btn-danger btn-small"
                                onclick="deleteRequest('${r.id}')">

                                Delete

                            </button>

                        `

                        : ''
                    }

                </td>

            </tr>

        `).join('')

        : `

            <tr>

                <td colspan="8">

                    <div class="empty">

                        No payment requests match your filters.

                    </div>

                </td>

            </tr>

        `;
}


// =====================================================
// REFRESH PAYMENT REQUESTS
// =====================================================

async function refreshData() {

    if (!requireSession()) return;

    try {

        await loadRequests();

        render();

    } catch (err) {

        notifyError(err.message);
    }
}


// =====================================================
// ADD / EDIT PAYMENT REQUEST
// =====================================================

function requestTradeInvoice(id) {
    if (!requireSession()) return;
    if (current.role !== 'Admin') return notifyError('Only Admin users can request trade invoices.');
    const r = requests.find(x => x.id === id && x.status === 'Paid');
    if (!r) return notifyError('Only Paid requests can be sent for trade invoicing.');
    closeModal(); SPMSTrade.select(r.id); go('trade');
}

function openRequest(id) {

    if (!requireSession()) return;


    const r = requests.find(x => x.id === id) || {

        id: null,

        date: today(),

        company: '',

        paymentName: '',

        vendor: VENDORS[0],

        currency: 'GBP',

        amount: '',

        status: 'Working',

        settled: '',

        bank: '',

        statement: ''
    };


    const showBank =
        SETTLEMENT_STATUSES.includes(r.status);


    document.getElementById('modalRoot')
        .innerHTML = `

        <div
            class="modal-backdrop"
            id="backdrop">

            <form
                class="modal"
                id="requestForm">

                <div class="modal-head">

                    <h2>

                        ${
                            id
                                ? 'Edit Payment Request'
                                : 'New Payment Request'
                        }

                    </h2>

                    <button
                        type="button"
                        class="close"
                        onclick="closeModal()">

                        ✕

                    </button>

                </div>


                <div class="form-grid">

                    <div class="field">

                        <label>Request Date *</label>

                        <input
                            name="date"
                            type="date"
                            required
                            value="${esc(r.date)}"
                        >

                    </div>


                    <div class="field">

                        <label>Company *</label>

                        <input
                            name="company"
                            required
                            value="${esc(r.company)}"
                            placeholder="Company name"
                        >

                    </div>


                    <div class="field">

                        <label>Payment Name *</label>

                        <input
                            name="paymentName"
                            required
                            value="${esc(r.paymentName)}"
                            placeholder="Payment description"
                        >

                    </div>


                    <div class="field">

                        <label>Vendor *</label>

                        <select name="vendor">

                            ${
                                VENDORS.map(v => `

                                    <option ${
                                        r.vendor === v
                                            ? 'selected'
                                            : ''
                                    }>

                                        ${v}

                                    </option>

                                `).join('')
                            }

                        </select>

                    </div>


                    <div class="field">

                        <label>Currency *</label>

                        <select name="currency">

                            ${
                                [
                                    'GBP',
                                    'USD',
                                    'THB',
                                    'EUR',
                                    'CAD',
                                    'PKR',
                                    'AED',
                                    'SAR'

                                ].map(c => `

                                    <option ${
                                        r.currency === c
                                            ? 'selected'
                                            : ''
                                    }>

                                        ${c}

                                    </option>

                                `).join('')
                            }

                        </select>

                    </div>


                    <div class="field">

                        <label>Requested Amount *</label>

                        <input
                            name="amount"
                            type="number"
                            min="0"
                            step="0.01"
                            required
                            value="${esc(r.amount)}"
                        >

                    </div>


                    <div class="field span-2">

                        <label>Status *</label>

                        <select
                            name="status"
                            id="editStatus">

                            ${
                                STATUSES.map(s => `

                                    <option ${
                                        r.status === s
                                            ? 'selected'
                                            : ''
                                    }>

                                        ${s}

                                    </option>

                                `).join('')
                            }

                        </select>

                    </div>


                    <div class="field bank-field ${
                        showBank ? '' : 'hidden'
                    }">

                        <label>Settled Amount</label>

                        <input
                            name="settled"
                            type="number"
                            min="0"
                            step="0.01"
                            value="${esc(r.settled)}"
                            placeholder="Actual amount settled"
                        >

                    </div>


                    <div class="field bank-field ${
                        showBank ? '' : 'hidden'
                    }">

                        <label>Bank Name</label>

                        <input
                            name="bank"
                            value="${esc(r.bank)}"
                            placeholder="Bank name"
                        >

                    </div>


                    <div class="field span-2 bank-field ${
                        showBank ? '' : 'hidden'
                    }">

                        <label>Bank Statement Line</label>

                        <textarea
                            name="statement"
                            rows="2"
                            placeholder="Paste or enter the bank statement reference/line"
                        >${esc(r.statement)}</textarea>

                    </div>

                </div>


                <div class="notice">

                    Bank name, bank statement line and settled amount
                    are available for Paid, Trade Invoice and
                    TRM Reconciled statuses.

                </div>


                <div class="modal-actions">

                    <button
                        type="button"
                        class="btn btn-light"
                        onclick="closeModal()">

                        Cancel

                    </button>


                    <button
                        class="btn btn-primary"
                        id="saveRequestBtn"
                        type="submit">

                        Save Request

                    </button>

                </div>

            </form>

        </div>

    `;


    document.getElementById('editStatus')
        .onchange = e => {

            document.querySelectorAll('.bank-field')
                .forEach(x => {

                    x.classList.toggle(

                        'hidden',

                        !SETTLEMENT_STATUSES.includes(
                            e.target.value
                        )
                    );
                });
        };


// =====================================================
// SAVE PAYMENT REQUEST
// =====================================================

    document.getElementById('requestForm')
        .onsubmit = async e => {

            e.preventDefault();

            if (!requireSession()) return;


            const button =
                document.getElementById('saveRequestBtn');


            setBusy(button, true, 'Saving...');


            try {

                const d = Object.fromEntries(
                    new FormData(e.target).entries()
                );


                if (
                    !Number.isFinite(Number(d.amount)) ||
                    Number(d.amount) < 0
                ) {

                    throw new Error(
                        'Enter a valid requested amount.'
                    );
                }


                if (

                    d.settled !== '' &&

                    (
                        !Number.isFinite(Number(d.settled)) ||
                        Number(d.settled) < 0
                    )

                ) {

                    throw new Error(
                        'Enter a valid settled amount.'
                    );
                }


                const payload = toDb(d);

                let result;


                if (id) {

                    result = await db()

                        .from('spms_payment_requests')

                        .update(payload)

                        .eq('id', id)

                        .select()

                        .single();

                } else {

                    result = await db()

                        .from('spms_payment_requests')

                        .insert({

                            ...payload,

                            created_by: current.id

                        })

                        .select()

                        .single();
                }


                if (result.error) {

                    throw result.error;
                }


                if (!requireSession()) return;


                const mapped = fromDb(result.data);


                if (id) {

                    requests = requests.map(x =>

                        x.id === id ? mapped : x

                    );

                } else {

                    requests.unshift(mapped);
                }


                closeModal();


                // Rebuild page without removing filters.

                render();


            } catch (err) {

                notifyError(err.message);

            } finally {

                setBusy(button, false);
            }
        };
}


// =====================================================
// CLOSE MODAL
// =====================================================

function closeModal() {

    document.getElementById('modalRoot')
        .innerHTML = '';
}


// =====================================================
// DELETE PAYMENT REQUEST
// =====================================================

async function deleteRequest(id) {

    if (!requireSession()) return;

    if (current.role !== 'Admin') return;


    if (!confirm(
        'Permanently delete this payment request?'
    )) return;


    try {

        const { error } = await db()

            .from('spms_payment_requests')

            .delete()

            .eq('id', id);


        if (error) throw error;


        requests = requests.filter(
            r => r.id !== id
        );


        render();

    } catch (err) {

        notifyError(err.message);
    }
}


// =====================================================
// REPORTS PAGE
// =====================================================

function renderReports(root) {

    root.innerHTML = `

        <div class="page-head">

            <div>

                <h1>Reports</h1>

                <p>

                    Filter supplier payment requests
                    and export the matching records.

                </p>

            </div>

        </div>


        <div class="panel">

            <h3 class="section-title">

                Report filters

            </h3>


            <div class="report-grid">

                <div class="field">

                    <label>From date</label>

                    <input
                        type="date"
                        id="fromDate"
                    >

                </div>


                <div class="field">

                    <label>To date</label>

                    <input
                        type="date"
                        id="toDate"
                    >

                </div>


                <div class="field">

                    <label>Vendor</label>

                    <select id="reportVendor">

                        <option value="">
                            All vendors
                        </option>

                        ${
                            VENDORS.map(v =>

                                `<option>${v}</option>`

                            ).join('')
                        }

                    </select>

                </div>


                <div class="field">

                    <label>Status</label>

                    <select id="reportStatus">

                        <option value="">
                            All statuses
                        </option>

                        ${
                            STATUSES.map(s =>

                                `<option>${s}</option>`

                            ).join('')
                        }

                    </select>

                </div>

            </div>


            <div style="
                display:flex;
                gap:9px;
                margin-top:16px;
                flex-wrap:wrap
            ">

                <button
                    class="btn btn-primary"
                    id="runReport">

                    Apply Filters

                </button>


                <button
                    class="btn btn-light"
                    id="exportCsv">

                    Download CSV

                </button>


                <button
                    class="btn btn-light"
                    id="resetReport">

                    Reset

                </button>

            </div>

        </div>


        <div
            class="panel"
            style="margin-top:16px">

            <div style="
                display:flex;
                justify-content:space-between;
                align-items:center;
                margin-bottom:12px
            ">

                <h3
                    class="section-title"
                    style="margin:0">

                    Report results

                </h3>

                <b id="reportCount">

                    0 records

                </b>

            </div>


            <div class="table-wrap">

                <table>

                    <thead>

                        <tr>

                            <th>Date</th>

                            <th>Company</th>

                            <th>Payment</th>

                            <th>Vendor</th>

                            <th>Currency</th>

                            <th>Requested</th>

                            <th>Settled</th>

                            <th>Status</th>

                        </tr>

                    </thead>

                    <tbody id="reportRows"></tbody>

                </table>

            </div>

        </div>

    `;


    document.getElementById('runReport')
        .onclick = renderReportRows;


    document.getElementById('exportCsv')
        .onclick = exportCsv;


    document.getElementById('resetReport')
        .onclick = () => {

            [
                'fromDate',
                'toDate',
                'reportVendor',
                'reportStatus'

            ].forEach(id => {

                document.getElementById(id)
                    .value = '';
            });


            renderReportRows();
        };


    renderReportRows();
}


// =====================================================
// REPORT FILTERS
// =====================================================

function reportData() {

    const from = document
        .getElementById('fromDate')
        .value;


    const to = document
        .getElementById('toDate')
        .value;


    const v = document
        .getElementById('reportVendor')
        .value;


    const s = document
        .getElementById('reportStatus')
        .value;


    return requests.filter(r =>

        (!from || r.date >= from) &&

        (!to || r.date <= to) &&

        (!v || r.vendor === v) &&

        (!s || r.status === s)
    );
}


// =====================================================
// DISPLAY REPORT RECORDS
// =====================================================

function renderReportRows() {

    const rows = reportData();


    document.getElementById('reportCount')
        .textContent = rows.length + ' records';


    document.getElementById('reportRows')
        .innerHTML = rows.length

        ? rows.map(r => `

            <tr>

                <td>${esc(r.date)}</td>

                <td>${esc(r.company)}</td>

                <td>${esc(r.paymentName)}</td>

                <td>${esc(r.vendor)}</td>

                <td>${esc(r.currency)}</td>

                <td>${money(r.amount, r.currency)}</td>

                <td>

                    ${
                        r.settled === ''
                            ? '—'
                            : money(r.settled, r.currency)
                    }

                </td>

                <td>${statusTag(r.status)}</td>

            </tr>

        `).join('')

        : `

            <tr>

                <td colspan="8">

                    <div class="empty">

                        No matching records.

                    </div>

                </td>

            </tr>

        `;
}


// =====================================================
// EXPORT REPORT TO CSV
// =====================================================

function exportCsv() {

    if (!requireSession()) return;


    const rows = reportData();


    const headers = [

        'Request Date',

        'Company',

        'Payment Name',

        'Vendor',

        'Currency',

        'Requested Amount',

        'Settled Amount',

        'Status',

        'Bank Name',

        'Bank Statement Line'
    ];


    const values = rows.map(r => [

        r.date,

        r.company,

        r.paymentName,

        r.vendor,

        r.currency,

        r.amount,

        r.settled,

        r.status,

        r.bank,

        r.statement
    ]);


    const csv = [headers, ...values]

        .map(row =>

            row.map(x =>

                '"' +
                String(x ?? '').replaceAll('"', '""') +
                '"'

            ).join(',')

        ).join('\r\n');


    const blob = new Blob(

        ['\ufeff' + csv],

        {
            type: 'text/csv;charset=utf-8;'
        }
    );


    const url = URL.createObjectURL(blob);

    const a = document.createElement('a');

    a.href = url;

    a.download = 'supplier-payment-requests.csv';

    a.click();

    URL.revokeObjectURL(url);
}


// =====================================================
// USER MANAGEMENT
// =====================================================

async function renderUsers(root) {

    if (!requireSession()) return;

    if (current.role !== 'Admin') return;


    root.innerHTML = `

        <div class="page-head">

            <div>

                <h1>User Management</h1>

                <p>

                    Admin-only access to create
                    and deactivate system users.

                </p>

            </div>


            <button
                class="btn btn-primary"
                id="addUser">

                ＋ Create User

            </button>

        </div>


        <div class="notice">

            Only administrators can manage users.
            Removing a user deactivates their SPMS access;
            it does not erase historical payment records.

        </div>


        <div class="table-wrap">

            <table style="min-width:700px">

                <thead>

                    <tr>

                        <th>Name</th>

                        <th>Email</th>

                        <th>Role</th>

                        <th>Account</th>

                        <th>Action</th>

                    </tr>

                </thead>


                <tbody id="userRows">

                    <tr>

                        <td colspan="5">

                            <div class="empty">

                                Loading users...

                            </div>

                        </td>

                    </tr>

                </tbody>

            </table>

        </div>

    `;


    document.getElementById('addUser')
        .onclick = openUser;


    try {

        const { data, error } = await db()

            .from('spms_users')

            .select(
                'id,full_name,email,role,is_active'
            )

            .order('full_name');


        if (error) throw error;


        if (!current || page !== 'users') return;


        users = data || [];


        document.getElementById('userRows')
            .innerHTML = users.length

            ? users.map(u => `

                <tr>

                    <td>

                        <b>${esc(u.full_name || '')}</b>

                    </td>

                    <td>${esc(u.email)}</td>

                    <td>${esc(u.role)}</td>

                    <td>

                        ${
                            u.is_active

                                ? '<span class="status paid">Active</span>'

                                : '<span class="status cancel-payment-request">Inactive</span>'
                        }

                    </td>


                    <td>

                        ${
                            u.id === current.id

                            ? `

                                <span class="muted">

                                    Current user

                                </span>

                            `

                            : `

                                <button
                                    class="btn btn-danger btn-small"
                                    onclick="removeUser('${u.id}',${u.is_active})">

                                    ${
                                        u.is_active
                                            ? 'Deactivate'
                                            : 'Already inactive'
                                    }

                                </button>

                            `
                        }

                    </td>

                </tr>

            `).join('')

            : `

                <tr>

                    <td colspan="5">

                        <div class="empty">

                            No users found.

                        </div>

                    </td>

                </tr>

            `;


    } catch (err) {

        if (!document.getElementById('userRows')) {

            return;
        }


        document.getElementById('userRows')
            .innerHTML = `

                <tr>

                    <td colspan="5">

                        <div class="empty">

                            Could not load users:
                            ${esc(err.message)}

                        </div>

                    </td>

                </tr>

            `;
    }
}


// =====================================================
// CREATE NEW USER
// =====================================================

function openUser() {

    if (!requireSession()) return;

    if (current.role !== 'Admin') return;


    document.getElementById('modalRoot')
        .innerHTML = `

        <div class="modal-backdrop">

            <form
                class="modal"
                id="userForm"
                style="max-width:480px">

                <div class="modal-head">

                    <h2>Create User</h2>


                    <button
                        type="button"
                        class="close"
                        onclick="closeModal()">

                        ✕

                    </button>

                </div>


                <div class="field">

                    <label>Full name *</label>

                    <input
                        name="name"
                        required
                    >

                </div>


                <div class="field">

                    <label>Email *</label>

                    <input
                        name="email"
                        type="email"
                        required
                    >

                </div>


                <div class="field">

                    <label>Temporary password *</label>

                    <input
                        name="password"
                        type="password"
                        minlength="8"
                        required
                    >

                </div>


                <div class="field">

                    <label>Role</label>

                    <select name="role">

                        <option>User</option>

                        <option>Admin</option>

                    </select>

                </div>


                <div class="notice">

                    The account will be created through
                    a protected Supabase Edge Function.
                    The password is handled by Supabase Auth
                    and is never stored in spms_users.

                </div>


                <div class="modal-actions">

                    <button
                        type="button"
                        class="btn btn-light"
                        onclick="closeModal()">

                        Cancel

                    </button>


                    <button
                        class="btn btn-primary"
                        id="createUserBtn">

                        Create User

                    </button>

                </div>

            </form>

        </div>

    `;


    document.getElementById('userForm')
        .onsubmit = async e => {

            e.preventDefault();

            if (!requireSession()) return;


            const btn = document.getElementById(
                'createUserBtn'
            );


            setBusy(btn, true, 'Creating...');


            try {

                const d = Object.fromEntries(
                    new FormData(e.target).entries()
                );


                const { data, error } = await db()

                    .functions.invoke(

                        'spms-admin-users',

                        {

                            body: {

                                action: 'create',

                                name: d.name,

                                email: d.email,

                                password: d.password,

                                role: d.role
                            }
                        }
                    );


                if (error) throw error;


                if (data?.error) {

                    throw new Error(data.error);
                }


                if (!requireSession()) return;


                closeModal();


                await renderUsers(

                    document.getElementById('pageContent')

                );


            } catch (err) {

                notifyError(

                    err.message +

                    (
                        String(err.message).includes('not found')

                            ? ' — deploy the spms-admin-users Edge Function first.'

                            : ''
                    )
                );

            } finally {

                setBusy(btn, false);
            }
        };
}


// =====================================================
// DEACTIVATE USER
// =====================================================

async function removeUser(id, isActive) {

    if (!requireSession()) return;


    if (
        !isActive ||
        current.role !== 'Admin'
    ) return;


    if (!confirm(
        'Deactivate this user? They will no longer be able to access SPMS.'
    )) return;


    try {

        const { data, error } = await db()

            .functions.invoke(

                'spms-admin-users',

                {

                    body: {

                        action: 'deactivate',

                        user_id: id
                    }
                }
            );


        if (error) throw error;


        if (data?.error) {

            throw new Error(data.error);
        }


        if (!requireSession()) return;


        await renderUsers(

            document.getElementById('pageContent')

        );


    } catch (err) {

        notifyError(

            err.message +

            ' — confirm that the spms-admin-users Edge Function is deployed.'

        );
    }
}


// =====================================================
// INITIALIZE SPMS
// =====================================================

restoreSession();


// =====================================================
// END OF APP.JS
// =====================================================
