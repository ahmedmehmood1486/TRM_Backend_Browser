/* ==========================================================
   SPMS - TRM TRADE INVOICE AUTOMATION

   File: browser_scripts/dom-adapter.js
   Version: 3.0

   Features:
   - Exact supplier selection
   - Branch selection
   - Fetch purchases
   - Folder identification
   - Closing amount verification
   - Negative refund support
   - Automatic checkbox selection
   - Full amount entry
   - Reference entry
   - Post date verification
   - Create Trade Invoice
   - Automatic TRM confirmation popup handling
   - Duplicate confirmation prevention
   ========================================================== */

(() => {

    'use strict';

    /* ======================================================
       INITIALIZATION
       ====================================================== */

    if (globalThis.TRMWorkerAdapter) {
        return;
    }

    if (
        !globalThis.TRMConnection ||
        TRMConnection.classify(location.href) !== 'purchase'
    ) {
        return;
    }

    const E = globalThis.InvoiceEngine;

    let prepared = null;


    /* ======================================================
       BASIC UTILITIES
       ====================================================== */

    const txt = element => {

        return E.tidy(element?.textContent);

    };


    const norm = value => {

        return E.tidy(value)
            .replace(/\s+/g, ' ')
            .toUpperCase();

    };


    const vis = element => {

        return !!element &&
            element.isConnected &&
            element.getClientRects().length > 0 &&
            getComputedStyle(element).visibility !== 'hidden' &&
            getComputedStyle(element).display !== 'none';

    };


    const err = message => {

        throw new Error(message);

    };


    /* ======================================================
       BUTTON IDENTIFICATION
       ====================================================== */

    function button(label) {

        const buttons = [

            ...document.querySelectorAll(

                'button,' +
                'input[type="button"],' +
                'input[type="submit"],' +
                'a[role="button"]'

            )

        ].filter(element => {

            const text = element.tagName === 'INPUT'
                ? element.value
                : element.textContent;

            return vis(element) &&
                norm(text) === norm(label) &&
                !element.disabled;

        });

        if (!buttons.length) {

            err(
                'Could not locate the ' +
                label +
                ' control in TRM.'
            );

        }

        return buttons[0];

    }


    /* ======================================================
       INPUT FIELD IDENTIFICATION
       ====================================================== */

    function inputBy(placeholder, label) {

        const inputs = [

            ...document.querySelectorAll(

                'input:not([type="hidden"])' +
                ':not([type="checkbox"])'

            )

        ].filter(element =>

            vis(element) &&
            !element.disabled &&
            norm(element.placeholder) === norm(placeholder)

        );

        if (inputs.length === 1) {

            return inputs[0];

        }

        const labels = [

            ...document.querySelectorAll('label')

        ].filter(element =>

            vis(element) &&
            norm(element.textContent) === norm(label)

        );

        if (labels.length === 1) {

            const currentLabel = labels[0];

            const element =

                currentLabel.control ||

                currentLabel.parentElement.querySelector(

                    'input:not([type="hidden"])'

                );

            if (vis(element) && !element.disabled) {

                return element;

            }

        }

        err(
            'Could not uniquely identify TRM ' +
            label +
            ' field.'
        );

    }


    /* ======================================================
       FIND FIELD USING LABEL
       ====================================================== */

    function fieldFor(label) {

        const labels = [

            ...document.querySelectorAll('label')

        ].filter(element =>

            vis(element) &&
            norm(element.textContent) === norm(label)

        );

        if (labels.length === 1) {

            return labels[0].control ||

                labels[0].parentElement.querySelector(

                    'select,' +
                    'input,' +
                    '[role="combobox"],' +
                    '.select2-selection'

                );

        }

        return null;

    }


    /* ======================================================
       SUPPLIER IDENTIFICATION
       ====================================================== */

    const supplierSelector =

        'form#fetch-sales-form select[name="supplier_id"]';


    function supplierField() {

        const fields = [

            ...document.querySelectorAll(supplierSelector)

        ];

        return fields.length === 1
            ? fields[0]
            : null;

    }


    function supplierName() {

        return txt(

            supplierField()?.selectedOptions[0]

        );

    }


    /* ======================================================
       BRANCH IDENTIFICATION
       ====================================================== */

    function branchName() {

        const element = fieldFor('Branch');

        if (element?.tagName === 'SELECT') {

            return txt(element.selectedOptions[0]);

        }

        return element?.value || txt(element);

    }


    /* ======================================================
       READ TRM PURCHASE ORDER TABLE
       ====================================================== */

    function read() {

        if (

            TRMConnection.classify(location.href)
            !== 'purchase'

        ) {

            err(
                'Open the TRM Purchase Order page first.'
            );

        }


        /* Check Highlight Folder filter */

        const filter = [

            ...document.querySelectorAll('input')

        ].find(element =>

            vis(element) &&

            norm(element.placeholder) === 'FOLDER NUMBER'

        );

        if (filter && E.tidy(filter.value)) {

            err(
                'Clear the Highlight Folder filter before ' +
                'scanning. It can auto-select every closing.'
            );

        }


        /* Locate visible purchase tables */

        const tables = [

            ...document.querySelectorAll('table')

        ].filter(vis);

        let table;

        let header;

        let cols;


        /* Identify correct table headers */

        for (const currentTable of tables) {

            const tableRows = [

                ...currentTable.querySelectorAll(
                    'thead tr,tr'
                )

            ];

            for (const tr of tableRows) {

                if (!vis(tr)) {
                    continue;
                }

                const names = [

                    ...tr.cells

                ].map(cell =>

                    norm(txt(cell))

                );

                const fi = names.indexOf('FOLDER');

                const ai = names.indexOf('AMOUNT');

                const si = names.indexOf('SERVICE');

                if (

                    fi >= 0 &&
                    ai >= 0 &&
                    si >= 0

                ) {

                    table = currentTable;

                    header = tr;

                    cols = {

                        fi,

                        ai,

                        si,

                        ri: names.indexOf('REFERENCE')

                    };

                    break;

                }

            }

            if (table) {
                break;
            }

        }


        if (!table) {

            err(
                'Purchase rows not found. Choose the supplier ' +
                'and click Fetch Purchases in TRM before scanning.'
            );

        }


        /* ==================================================
           READ INDIVIDUAL CLOSING RECORDS
           ================================================== */

        const rows = [];

        let index = 0;


        for (const tr of [...table.rows]) {

            if (

                tr === header ||

                !vis(tr) ||

                tr.closest('thead')

            ) {

                continue;

            }


            const check = tr.querySelector(

                'input[type="checkbox"]'

            );


            if (

                !check ||

                check.disabled ||

                (

                    !vis(check) &&

                    !vis(

                        check.closest('label') ||

                        check.parentElement

                    )

                )

            ) {

                continue;

            }


            const cells = [...tr.cells];


            if (

                cells.length <= Math.max(

                    cols.ai,

                    cols.fi,

                    cols.si

                )

            ) {

                continue;

            }


            const folder = txt(cells[cols.fi]);


            const amountText = E.tidy(

                cells[cols.ai]

                    .querySelector('input')

                    ?.value

                ??

                txt(cells[cols.ai])

            );


            if (!folder) {

                continue;

            }


            let amount;


            try {

                amount = E.money(

                    amountText,

                    {

                        allowNegative: true

                    }

                );

            } catch (error) {

                err(

                    'TRM contains an unreadable amount ' +

                    'in folder ' +

                    folder +

                    ': ' +

                    amountText

                );

            }


            const reference = cols.ri >= 0

                ? txt(cells[cols.ri])

                : '';


            const service = txt(cells[cols.si]);


            let stable = check.getAttribute('value');


            if (!stable || stable === 'on') {

                stable = check.id || '';

            }


            const key = JSON.stringify([

                folder,

                amount,

                reference,

                service,

                stable,

                index++

            ]);


            rows.push({

                id: key,

                folder,

                amount,

                reference,

                service,

                selected: check.checked,

                check

            });

        }


        /* ==================================================
           CHECK HIDDEN SELECTED RECORDS
           ================================================== */

        const hiddenSelected = [

            ...table.querySelectorAll('tr')

        ].some(tr =>

            !vis(tr) &&

            tr.querySelector(
                'input[type=checkbox]:checked'
            )

        );


        if (hiddenSelected) {

            err(
                'TRM has hidden selected closing records. ' +
                'Clear the filter and reset selection.'
            );

        }


        if (!rows.length) {

            err(
                'No visible selectable closings found. ' +
                'Clear the Highlight Folder filter and fetch purchases.'
            );

        }


        /* ==================================================
           CHECK PAGINATION
           ================================================== */

        const pagination = [

            ...document.querySelectorAll(

                '.pagination,' +

                '[aria-label*="pagination" i]'

            )

        ].some(page =>

            vis(page) &&

            [

                ...page.querySelectorAll('a,button')

            ].filter(element =>

                vis(element) &&

                !element.disabled &&

                !element.closest('.disabled')

            ).length > 1

        );


        if (pagination) {

            err(
                'TRM appears to paginate results. ' +
                'Display all purchase rows before scanning.'
            );

        }


        /* ==================================================
           RETURN PURCHASE SNAPSHOT
           ================================================== */

        return {

            supplier: supplierName(),

            branch: branchName(),

            rows,

            signature: JSON.stringify(

                rows.map(row => row.id)

            ),

            url: location.href

        };

    }


    /* ======================================================
       PUBLIC SNAPSHOT FOR PYTHON
       ====================================================== */

    const publicSnapshot = snapshot => ({

        supplier: snapshot.supplier,

        branch: snapshot.branch,

        rows: snapshot.rows.map(

            ({check, ...data}) => data

        ),

        signature: snapshot.signature,

        url: snapshot.url

    });


    /* ======================================================
       SET INPUT VALUE AND TRIGGER EVENTS
       ====================================================== */

    function setInput(element, value) {

        if (element.readOnly) {

            if (element.value !== value) {

                err(
                    'TRM field is read-only and does not ' +
                    'match expected value.'
                );

            }

            return;

        }


        const setter = Object.getOwnPropertyDescriptor(

            HTMLInputElement.prototype,

            'value'

        ).set;


        setter.call(element, value);


        element.dispatchEvent(

            new Event('input', {

                bubbles: true

            })

        );


        element.dispatchEvent(

            new Event('change', {

                bubbles: true

            })

        );

    }


    /* ======================================================
       VERIFY EXACT SUPPLIER AND BRANCH
       ====================================================== */

    function verifySupplier(snapshot, name, branch) {

        const native = supplierField();

        const url = new URL(location.href);

        const fetchedId =

            url.searchParams.get('supplier_id');


        if (

            !native ||

            !fetchedId ||

            url.searchParams.getAll(
                'supplier_id'
            ).length !== 1 ||

            String(native.value) !== fetchedId

        ) {

            err(
                'The selected supplier differs from ' +
                'the fetched purchase list. ' +
                'Click Fetch Purchases again.'
            );

        }


        if (

            !snapshot.supplier ||

            norm(snapshot.supplier) !== norm(name)

        ) {

            err(

                'TRM supplier could not be verified. ' +

                'Expected "' +

                name +

                '"; read "' +

                snapshot.supplier +

                '". Select the exact supplier ' +

                'and Fetch Purchases.'

            );

        }


        if (

            branch &&

            norm(snapshot.branch) !== norm(branch)

        ) {

            err(
                'TRM branch does not match the requested branch.'
            );

        }

    }


    /* ======================================================
       IDENTIFY POST DATE FIELD
       ====================================================== */

    function dateInput() {

        const dateFields = [

            ...document.querySelectorAll(

                'input[type="date"]'

            )

        ].filter(vis);


        if (dateFields.length === 1) {

            return dateFields[0];

        }


        const element = fieldFor('POST DATE');


        if (

            element?.tagName === 'INPUT' &&

            vis(element)

        ) {

            return element;

        }


        const dates = [

            ...document.querySelectorAll('input')

        ].filter(element =>

            vis(element) &&

            /^\d{4}-\d{2}-\d{2}$/.test(element.value) &&

            !element.disabled

        );


        if (dates.length === 1) {

            return dates[0];

        }


        err(
            'TRM post date input could not be identified.'
        );

    }


    /* ======================================================
       FINAL PREPARED INVOICE VERIFICATION
       ====================================================== */

    function verifyPrepared(plan) {

        const snapshot = read();


        verifySupplier(

            snapshot,

            plan.supplier,

            plan.branch

        );


        if (

            snapshot.signature !== plan.signature

        ) {

            err(
                'TRM row list changed. Scan and match again.'
            );

        }


        const actual = snapshot.rows.filter(

            row => row.selected

        );


        const actualIds = JSON.stringify(

            actual.map(row => row.id).sort()

        );


        const expectedIds = JSON.stringify(

            [...plan.ids].sort()

        );


        if (actualIds !== expectedIds) {

            err(
                'TRM selected closing rows changed. Prepare again.'
            );

        }


        const total = actual.reduce(

            (sum, row) => sum + row.amount,

            0

        );


        if (total !== plan.total) {

            err(
                'Selected rows do not equal invoice total.'
            );

        }


        const full = inputBy(

            'Amount',

            'FULL AMOUNT'

        );


        const reference = inputBy(

            'Enter Reference',

            'REFERENCE'

        );


        if (E.money(full.value) !== total) {

            err(
                'TRM FULL AMOUNT does not match ' +
                'selected closing total.'
            );

        }


        if (

            E.tidy(reference.value) !== plan.reference

        ) {

            err('TRM reference changed.');

        }


        const dateElement = dateInput();


        if (dateElement.value !== plan.date) {

            err('TRM post date changed.');

        }


        return {

            total,

            count: actual.length,

            reference: plan.reference,

            date: plan.date

        };

    }


    /* ======================================================
       PREPARE TRADE INVOICE
       ====================================================== */

    async function prepare(plan) {

        prepared = null;


        const snapshot = read();


        verifySupplier(

            snapshot,

            plan.supplier,

            plan.branch

        );


        if (

            snapshot.signature !== plan.signature

        ) {

            err('TRM table changed. Scan again.');

        }


        const ids = new Set(plan.ids);


        if (

            ids.size !== plan.ids.length ||

            !ids.size

        ) {

            err('Invalid closing selection.');

        }


        const targets = snapshot.rows.filter(

            row => ids.has(row.id)

        );


        const selectionTotal = targets.reduce(

            (sum, row) => sum + row.amount,

            0

        );


        if (

            targets.length !== ids.size ||

            selectionTotal !== plan.total

        ) {

            err(
                'Closing selection does not equal ' +
                'requested invoice total.'
            );

        }


        /* Never clear unrelated checked rows silently */

        if (

            snapshot.rows.some(

                row => row.selected && !ids.has(row.id)

            )

        ) {

            err(
                'TRM already has unrelated checked closings. ' +
                'Uncheck them in TRM, then scan again.'
            );

        }


        /* Verify required input fields */

        const full = inputBy(

            'Amount',

            'FULL AMOUNT'

        );


        const reference = inputBy(

            'Enter Reference',

            'REFERENCE'

        );


        const date = dateInput();


        /* ==================================================
           ENTER POST DATE
           ================================================== */

        if (date.value !== plan.date) {

            if (date.readOnly) {

                err(
                    'Set the requested post date manually ' +
                    'in TRM first.'
                );

            }

            setInput(date, plan.date);

        }


        /* ==================================================
           SELECT EXACT CLOSING CHECKBOXES
           ================================================== */

        for (const row of targets) {

            if (!row.check.checked) {

                if (!row.check.isConnected) {

                    err(
                        'TRM re-rendered during selection. Rescan.'
                    );

                }


                row.check.click();


                if (!row.check.checked) {

                    err(
                        'A TRM closing checkbox did not ' +
                        'remain selected.'
                    );

                }

            }

        }


        /* ==================================================
           ALLOW TRM TO CALCULATE FULL AMOUNT
           ================================================== */

        await new Promise(resolve =>

            setTimeout(resolve, 250)

        );


        const freshFull = inputBy(

            'Amount',

            'FULL AMOUNT'

        );


        if (!E.tidy(freshFull.value)) {

            setInput(

                freshFull,

                E.fmt(plan.total)

            );

        }


        if (

            E.money(freshFull.value) !== plan.total

        ) {

            err(
                'TRM calculated FULL AMOUNT differently. ' +
                'Review the checked rows.'
            );

        }


        /* ==================================================
           ENTER INVOICE REFERENCE
           ================================================== */

        setInput(

            inputBy(

                'Enter Reference',

                'REFERENCE'

            ),

            plan.reference

        );


        /* ==================================================
           VERIFY AND SAVE PREPARED PLAN
           ================================================== */

        const result = verifyPrepared(plan);


        prepared = {

            ...plan

        };


        return result;

    }


    /* ======================================================
       AUTOMATIC SUPPLIER SELECTION AND FETCH
       ====================================================== */

    async function fetchExact(supplier, branch) {

        const deadline = Date.now() + 15000;


        async function waitFor(probe, message) {

            do {

                const value = probe();

                if (value) {

                    return value;

                }

                await new Promise(resolve =>

                    setTimeout(resolve, 200)

                );

            } while (Date.now() < deadline);


            err(message);

        }


        if (!norm(supplier)) {

            err('Empty supplier.');

        }


        const supplierElement = await waitFor(

            () => supplierField(),

            'Supplier form missing or ambiguous.'

        );


        const form = supplierElement.form;


        /* ==================================================
           VALIDATE PURCHASE FILTER FORM
           ================================================== */

        function validateForm() {

            if (

                !form ||

                form.id !== 'fetch-sales-form' ||

                supplierElement !== supplierField() ||

                form.method.toLowerCase() !== 'get' ||

                new URL(

                    form.action,

                    location.href

                ).origin !== location.origin ||

                TRMConnection.classify(

                    new URL(

                        form.action,

                        location.href

                    ).href

                ) !== 'purchase'

            ) {

                err('Unexpected purchase filter form.');

            }

        }


        validateForm();


        /* ==================================================
           SELECT EXACT DROPDOWN OPTION
           ================================================== */

        async function choose(field, name, label) {

            const option = await waitFor(() => {

                const options = [

                    ...field.options

                ].filter(option =>

                    norm(option.textContent) === norm(name)

                );


                if (options.length > 1) {

                    err(

                        label +

                        ' has duplicate exact matches.'

                    );

                }


                const option = options[0];


                if (

                    !option ||

                    field.disabled ||

                    option.disabled ||

                    option.closest('optgroup[disabled]')

                ) {

                    return null;

                }


                if (

                    !option.value.trim() ||

                    [

                        ...field.options

                    ].filter(item =>

                        item.value === option.value

                    ).length !== 1

                ) {

                    err(

                        label +

                        ' has an invalid or duplicate ID.'

                    );

                }


                return option;

            },

            label +

            ' exact option unavailable or disabled.'

            );


            field.value = option.value;


            for (const event of ['input', 'change']) {

                field.dispatchEvent(

                    new Event(event, {

                        bubbles: true

                    })

                );

            }


            return option.value;

        }


        /* ==================================================
           SELECT SUPPLIER
           ================================================== */

        const id = await choose(

            supplierElement,

            supplier,

            'Supplier'

        );


        /* ==================================================
           SELECT BRANCH IF PROVIDED
           ================================================== */

        if (branch) {

            const branchElement = await waitFor(() => {

                const element = fieldFor('Branch');


                return (

                    element?.tagName === 'SELECT' &&

                    element.form === form

                )

                    ? element

                    : null;

            },

            'Branch selector not recognized.'

            );


            await choose(

                branchElement,

                branch,

                'Branch'

            );

        }


        /* ==================================================
           FIND FETCH PURCHASES BUTTON
           ================================================== */

        const fetchButton = await waitFor(() => {

            const buttons = [

                ...form.querySelectorAll(

                    'button,' +

                    'input[type="button"],' +

                    'input[type="submit"],' +

                    'a[role="button"]'

                )

            ].filter(element => {

                const text =

                    element.tagName === 'INPUT'

                        ? element.value

                        : element.textContent;


                return vis(element) &&

                    !element.disabled &&

                    norm(text) === 'FETCH PURCHASES';

            });


            if (buttons.length > 1) {

                err('Multiple Fetch Purchases buttons.');

            }


            return buttons[0];

        },

        'Fetch Purchases button unavailable.'

        );


        validateForm();


        /* ==================================================
           VERIFY SUPPLIER BEFORE FETCHING
           ================================================== */

        if (

            supplierElement.value !== id ||

            norm(supplierName()) !== norm(supplier)

        ) {

            err('Selected supplier changed.');

        }


        if (

            branch &&

            norm(branchName()) !== norm(branch)

        ) {

            err('Selected branch changed.');

        }


        if (

            fetchButton.hasAttribute('formaction') ||

            fetchButton.hasAttribute('formmethod') ||

            (

                fetchButton.form &&

                fetchButton.form !== form

            )

        ) {

            err('Unexpected fetch button destination.');

        }


        const existingTable = [

            ...document.querySelectorAll('table')

        ].some(table =>

            vis(table) &&

            table.querySelector(

                'input[type="checkbox"]'

            )

        );


        if (existingTable) {

            err(
                'Purchase table already present before fetch.'
            );

        }


        /* ==================================================
           FETCH PURCHASES
           ================================================== */

        fetchButton.click();


        return true;

    }


    /* ======================================================
       TRM CONFIRMATION POPUP DETECTION

       Expected popup:

       Are you sure to proceed?

       Because this will generate Invoice!

       Yes, I'm Sure!
       Not Now
       ====================================================== */

    const dialogSelector = [

        '.swal2-popup',

        '.swal2-modal',

        '.swal-modal',

        '.sweet-alert',

        '[role="dialog"]',

        '[role="alertdialog"]',

        'dialog[open]'

    ].join(',');


    function visibleDialogs() {

        const dialogs = [

            ...document.querySelectorAll(dialogSelector)

        ].filter(vis);


        return dialogs.filter(dialog =>

            !dialogs.some(other =>

                other !== dialog &&

                dialog.contains(other)

            )

        );

    }


    /* ======================================================
       CREATE TRADE INVOICE WITH AUTOMATIC CONFIRMATION
       ====================================================== */

    async function clickCreate() {

        const plan = prepared;


        /* Consume preparation once to prevent repeat clicks */

        prepared = null;


        if (!plan) {

            err('No prepared invoice.');

        }


        /* ==================================================
           REVERIFY INVOICE BEFORE CREATION
           ================================================== */

        const checked = verifyPrepared(plan);


        const url = location.href;


        /* Stop if another popup already exists */

        if (visibleDialogs().length) {

            err(
                'Pre-existing dialog. Invoice stopped.'
            );

        }


        /* ==================================================
           CLICK CREATE TRADE INVOICE
           ================================================== */

        const createButton = button(

            'Create Trade Invoice'

        );


        const createButtonText =

            createButton.tagName === 'INPUT'

                ? createButton.value

                : createButton.textContent;


        if (

            norm(createButtonText) !==

            'CREATE TRADE INVOICE'

        ) {

            err('Unexpected invoice control.');

        }


        createButton.click();


        /* ==================================================
           WAIT FOR CONFIRMATION POPUP
           ================================================== */

        const until = performance.now() + 7000;


        const clean = text =>

            norm(text).replace(/[’‘]/g, "'");


        while (performance.now() < until) {

            await new Promise(resolve =>

                setTimeout(resolve, 100)

            );


            const dialogs = visibleDialogs();


            if (!dialogs.length) {

                continue;

            }


            if (dialogs.length !== 1) {

                err(

                    'Multiple dialogs. No confirmation.'

                );

            }


            const dialog = dialogs[0];


            /* ==============================================
               FIND CONFIRMATION AND CANCEL BUTTONS
               ============================================== */

            const buttons = [

                ...dialog.querySelectorAll(

                    'button,' +

                    '[role="button"],' +

                    'input[type="button"],' +

                    'input[type="submit"]'

                )

            ].filter(vis);


            const label = element => clean(

                element.tagName === 'INPUT'

                    ? element.value

                    : element.innerText

            );


            const yesButtons = buttons.filter(

                element =>

                    label(element) ===

                    "YES, I'M SURE!"

            );


            const noButtons = buttons.filter(

                element =>

                    label(element) ===

                    'NOT NOW'

            );


            /* Only accept the exact expected button pair */

            if (

                buttons.length !== 2 ||

                yesButtons.length !== 1 ||

                noButtons.length !== 1

            ) {

                continue;

            }


            /* ==============================================
               VERIFY EXACT CONFIRMATION MESSAGE
               ============================================== */

            const content = clean(dialog.innerText)

                .replace(/^!\s*/, '')

                .replace("YES, I'M SURE!", '')

                .replace('NOT NOW', '')

                .trim();


            const expectedContent =

                'ARE YOU SURE TO PROCEED? ' +

                'BECAUSE THIS WILL GENERATE INVOICE!';


            if (content !== expectedContent) {

                err(

                    'Unexpected confirmation message.'

                );

            }


            /* ==============================================
               VERIFY CONFIRMATION BUTTON IS ENABLED
               ============================================== */

            const confirmButton = yesButtons[0];


            if (

                confirmButton.disabled ||

                confirmButton.getAttribute(

                    'aria-disabled'

                ) === 'true'

            ) {

                continue;

            }


            /* ==============================================
               VERIFY TRM PAGE HAS NOT CHANGED
               ============================================== */

            if (

                location.href !== url ||

                TRMConnection.classify(url) !== 'purchase'

            ) {

                err('Invoice page changed.');

            }


            /* ==============================================
               FINAL AMOUNT AND CLOSING VERIFICATION
               ============================================== */

            verifyPrepared(plan);


            if (

                !confirmButton.isConnected ||

                !vis(confirmButton) ||

                !dialog.contains(confirmButton)

            ) {

                err('Dialog changed.');

            }


            /* ==============================================
               AUTOMATICALLY CLICK YES, I'M SURE!
               ============================================== */

            confirmButton.click();


            /*
             * The Python worker remains responsible for
             * confirming successful invoice creation and
             * obtaining the actual TRM invoice number.
             */


            return checked;

        }


        /* ==================================================
           CONFIRMATION POPUP NOT RECOGNIZED
           ================================================== */

        err(

            'No recognized invoice confirmation. ' +

            'Check TRM before retrying.'

        );

    }


    /* ======================================================
       EXPORT FUNCTIONS TO PYTHON PLAYWRIGHT WORKER
       ====================================================== */

    globalThis.TRMWorkerAdapter = {


        /* Fetch supplier purchases */

        fetch: fetchExact,


        /* Read supplier purchase records */

        snapshot: (supplier, branch) => {

            const snapshot = read();


            verifySupplier(

                snapshot,

                supplier,

                branch

            );


            return publicSnapshot(snapshot);

        },


        /* Prepare invoice fields and checkboxes */

        prepare: async plan => {

            return await prepare(plan);

        },


        /* Verify prepared invoice */

        verify: () => {

            if (!prepared) {

                err('No prepared invoice.');

            }

            return verifyPrepared(prepared);

        },


        /* Create invoice and handle confirmation */

        clickCreate

    };


})();
