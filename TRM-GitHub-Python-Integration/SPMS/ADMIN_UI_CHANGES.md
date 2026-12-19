# Website-only changes when preserving a newer SPMS app.js

If you have newer changes in your live SPMS, do not replace the complete app.js or index.html blindly. The supplied full files use the last available integrated website snapshot. Keep your existing config.js, Supabase client, daily-supplier-sheet files and unrelated modules.

1. In js/app.js, inside renderRequests, use the paid status AND Admin role:

```javascript
${current.role === 'Admin' && r.status === 'Paid'
    ? `<button class="btn btn-primary btn-small" onclick="requestTradeInvoice('${esc(r.id)}')">Request Trade Invoice</button>`
    : ''}
```

2. In requestTradeInvoice(id), insert immediately after requireSession():

```javascript
if (current.role !== 'Admin') {
    return notifyError('Only Admin users can request trade invoices.');
}
```

3. In showApp(), before the navigation call, hide trade-only navigation for non-admins and do not load a draft for a non-admin:

```javascript
document.querySelector('[data-page="trade"]')?.classList.toggle('hidden', current.role !== 'Admin');
go(current.role === 'Admin' && SPMSTrade.hasDraft(current.id) ? 'trade' : 'dashboard');
```

4. In go(p), extend the existing User Management restriction:

```javascript
if ((p === 'users' || p === 'trade') && current?.role !== 'Admin') return;
```

5. Replace the supplied js/spms-trade-invoices.js, js/spms-trm-protocol.js, js/trade-invoice-engine.js, js/trade-invoice-xlsx.js. If these scripts were not already included in your index.html, include the following in this order after your Supabase scripts but before app.js:

```html
<script src="js/trade-invoice-engine.js"></script>
<script src="js/trade-invoice-xlsx.js"></script>
<script src="js/spms-trm-protocol.js"></script>
<script src="js/spms-trade-invoices.js"></script>
```

Retain the existing Trade Invoice styles/nav from your integrated website. The supplied index.html is the last known integrated version if needed, but may omit newer unrelated edits.

## Optional Daily Supplier Sheet button (preserve latest file)

If your Daily Supplier Sheet includes a requestTradeInvoice button, hide that particular button for User accounts too. In your existing js/daily-supplier-sheet.js, after the authenticated profile has been loaded and validated:

```javascript
const trmButton = document.getElementById('requestTradeInvoice');
if (trmButton) trmButton.hidden = profile.data.role !== 'Admin';
```

If CSS overrides hidden, use trmButton.style.display = profile.data.role !== 'Admin' ? 'none' : ''; instead.

At the start of its existing onclick handler, after requireSession(), fetch and verify the role using the existing db and user:

```javascript
const {data: trmProfile, error: trmRoleError} = await db
  .from('spms_users').select('role,is_active').eq('id', user.id).single();
if (trmRoleError || !trmProfile?.is_active || trmProfile.role !== 'Admin') {
    throw new Error('Only Admin users can request trade invoices.');
}
```

Do not replace your newer Daily Supplier Sheet module; this is a targeted optional patch if that alternative button exists. Non-admin RPC requests are always rejected by the database even if someone alters UI HTML.
