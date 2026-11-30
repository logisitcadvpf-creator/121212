import AuthHelpers from "@/helpers/authHelpers";
import SweetAlerts from "@/helpers/sweetAlerts";

const API = "/api/ticket/discounts/";

const DiscountCrud = () => {
    const tbody = () => document.getElementById("discount-tbody");

    const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => (
        { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
    ));

    const num = (v) => {
        const n = parseFloat(v);
        return isNaN(n) ? 0 : n;
    };

    // Valor mostrado según el tipo (ej. "$13.000" o "10%")
    const fmtValue = (d) => d.kind === "FIXED"
        ? `$${num(d.amount).toLocaleString("es-AR")}`
        : `${num(d.percent)}%`;

    const kindLabel = (kind) => kind === "FIXED" ? "Tarifa fija" : "Descuento";
    const kindBadge = (kind) => kind === "FIXED"
        ? '<span class="badge bg-primary">Tarifa fija</span>'
        : '<span class="badge bg-info text-dark">Descuento</span>';

    const renderRow = (d) => {
        const tr = document.createElement("tr");
        tr.dataset.id = d.id;
        tr.dataset.kind = d.kind;
        tr.dataset.percent = d.percent ?? "";
        tr.dataset.amount = d.amount ?? "";
        tr.innerHTML = `
            <td class="d-label">${esc(d.label)}</td>
            <td class="text-center d-kind">${kindBadge(d.kind)}</td>
            <td class="text-center d-value">${fmtValue(d)}</td>
            <td class="text-center d-active">
                ${d.is_active
                    ? '<span class="badge bg-success">Activo</span>'
                    : '<span class="badge bg-secondary">Inactivo</span>'}
            </td>
            <td class="text-center">
                <button class="btn btn-sm btn-outline-primary btn-edit" type="button">Editar</button>
                <button class="btn btn-sm btn-outline-danger btn-delete" type="button">Eliminar</button>
            </td>`;
        return tr;
    };

    const renderEditRow = (tr, d) => {
        const isFixed = d.kind === "FIXED";
        const val = isFixed ? num(d.amount) : num(d.percent);
        tr.innerHTML = `
            <td><input type="text" class="form-control form-control-sm e-label" maxlength="50" value="${esc(d.label)}"></td>
            <td>
                <select class="form-select form-select-sm e-kind">
                    <option value="PERCENT" ${!isFixed ? "selected" : ""}>Descuento (%)</option>
                    <option value="FIXED" ${isFixed ? "selected" : ""}>Tarifa fija ($)</option>
                </select>
            </td>
            <td>
                <div class="input-group input-group-sm">
                    <span class="input-group-text e-prefix" ${isFixed ? "" : 'style="display:none;"'}>$</span>
                    <input type="number" class="form-control e-value" min="0" step="0.01" value="${val}">
                    <span class="input-group-text e-suffix" ${isFixed ? 'style="display:none;"' : ""}>%</span>
                </div>
            </td>
            <td class="text-center">
                <div class="form-check form-switch d-inline-block">
                    <input class="form-check-input e-active" type="checkbox" ${d.is_active ? "checked" : ""}>
                </div>
            </td>
            <td class="text-center">
                <button class="btn btn-sm btn-success btn-save" type="button">Guardar</button>
                <button class="btn btn-sm btn-secondary btn-cancel" type="button">Cancelar</button>
            </td>`;

        // Alternar prefijo/sufijo al cambiar el tipo en la fila.
        tr.querySelector(".e-kind").addEventListener("change", (e) => {
            const fixed = e.target.value === "FIXED";
            tr.querySelector(".e-prefix").style.display = fixed ? "" : "none";
            tr.querySelector(".e-suffix").style.display = fixed ? "none" : "";
        });
    };

    // Construye el payload {label, kind, percent|amount, is_active} validado.
    const buildPayload = (label, kind, value, isActive) => {
        if (!label) { SweetAlerts.error("Falta el identificador", "Ingrese un identificador."); return null; }
        if (kind === "FIXED") {
            if (isNaN(value) || value <= 0) {
                SweetAlerts.error("Monto inválido", "Ingrese un monto mayor a 0 para la tarifa fija.");
                return null;
            }
            return { label, kind, amount: value, is_active: isActive };
        }
        if (isNaN(value) || value < 0 || value > 100) {
            SweetAlerts.error("Porcentaje inválido", "Ingrese un porcentaje entre 0 y 100.");
            return null;
        }
        return { label, kind, percent: value, is_active: isActive };
    };

    const apiError = (err) => err.label?.[0] || err.percent?.[0] || err.amount?.[0]
        || err.non_field_errors?.[0] || err.detail || "No se pudo guardar.";

    const load = async () => {
        try {
            const r = await AuthHelpers.fetchWithCSRF(API, { method: "GET" });
            if (!r.ok) throw new Error("HTTP " + r.status);
            const data = await r.json();
            const body = tbody();
            body.innerHTML = "";
            if (!data.length) {
                body.innerHTML = '<tr><td colspan="5" class="text-center text-muted py-3">No hay tarifas ni descuentos cargados.</td></tr>';
                return;
            }
            data.forEach((d) => body.appendChild(renderRow(d)));
        } catch (e) {
            console.error("Error cargando ajustes:", e);
            tbody().innerHTML = '<tr><td colspan="5" class="text-center text-danger py-3">Error al cargar los datos.</td></tr>';
        }
    };

    const create = async (e) => {
        e.preventDefault();
        const label = document.getElementById("new-label").value.trim();
        const kind = document.getElementById("new-kind").value;
        const value = parseFloat(document.getElementById("new-value").value);
        const isActive = document.getElementById("new-active").checked;

        const payload = buildPayload(label, kind, value, isActive);
        if (!payload) return;

        try {
            const r = await AuthHelpers.fetchWithCSRF(API, { method: "POST", body: JSON.stringify(payload) });
            if (r.ok) {
                document.getElementById("discount-create-form").reset();
                document.getElementById("new-active").checked = true;
                syncCreateUnit();
                SweetAlerts.toast("success", "Guardado");
                load();
            } else {
                SweetAlerts.error("Error", apiError(await r.json().catch(() => ({}))));
            }
        } catch (err) {
            console.error("Error creando ajuste:", err);
            SweetAlerts.error("Error", "Ocurrió un error inesperado.");
        }
    };

    const save = async (tr) => {
        const id = tr.dataset.id;
        const label = tr.querySelector(".e-label").value.trim();
        const kind = tr.querySelector(".e-kind").value;
        const value = parseFloat(tr.querySelector(".e-value").value);
        const isActive = tr.querySelector(".e-active").checked;

        const payload = buildPayload(label, kind, value, isActive);
        if (!payload) return;

        try {
            const r = await AuthHelpers.fetchWithCSRF(`${API}${id}/`, { method: "PATCH", body: JSON.stringify(payload) });
            if (r.ok) {
                tr.replaceWith(renderRow(await r.json()));
                SweetAlerts.toast("success", "Actualizado");
            } else {
                SweetAlerts.error("Error", apiError(await r.json().catch(() => ({}))));
            }
        } catch (err) {
            console.error("Error actualizando ajuste:", err);
            SweetAlerts.error("Error", "Ocurrió un error inesperado.");
        }
    };

    const remove = async (tr) => {
        const id = tr.dataset.id;
        const label = tr.querySelector(".d-label")?.textContent || `#${id}`;
        const confirm = await SweetAlerts.actions.deleteGeneric(`"${label}"`);
        if (!confirm.isConfirmed) return;

        try {
            const r = await AuthHelpers.fetchWithCSRF(`${API}${id}/`, { method: "DELETE" });
            if (r.ok) {
                tr.remove();
                SweetAlerts.toast("success", "Eliminado");
                if (!tbody().children.length) load();
            } else {
                SweetAlerts.error("Error", "No se pudo eliminar.");
            }
        } catch (err) {
            console.error("Error eliminando ajuste:", err);
            SweetAlerts.error("Error", "Ocurrió un error inesperado.");
        }
    };

    const onTableClick = (e) => {
        const tr = e.target.closest("tr");
        if (!tr) return;
        if (e.target.classList.contains("btn-edit")) {
            renderEditRow(tr, {
                id: tr.dataset.id,
                label: tr.querySelector(".d-label").textContent,
                kind: tr.dataset.kind,
                percent: tr.dataset.percent,
                amount: tr.dataset.amount,
                is_active: tr.querySelector(".d-active .badge").classList.contains("bg-success"),
            });
        } else if (e.target.classList.contains("btn-save")) {
            save(tr);
        } else if (e.target.classList.contains("btn-cancel")) {
            load();
        } else if (e.target.classList.contains("btn-delete")) {
            remove(tr);
        }
    };

    // Ajusta prefijo/sufijo y límites del input del formulario de alta según el tipo.
    const syncCreateUnit = () => {
        const kind = document.getElementById("new-kind").value;
        const fixed = kind === "FIXED";
        document.getElementById("new-prefix").style.display = fixed ? "" : "none";
        document.getElementById("new-suffix").style.display = fixed ? "none" : "";
        document.getElementById("new-value-label").textContent = fixed ? "Monto" : "Porcentaje";
        const val = document.getElementById("new-value");
        if (fixed) { val.removeAttribute("max"); val.placeholder = "13000"; }
        else { val.max = "100"; val.placeholder = "10"; }
    };

    return {
        init: () => {
            document.getElementById("new-kind")?.addEventListener("change", syncCreateUnit);
            document.getElementById("discount-create-form")?.addEventListener("submit", create);
            tbody()?.addEventListener("click", onTableClick);
            syncCreateUnit();
            load();
        },
    };
};

document.addEventListener("DOMContentLoaded", () => {
    DiscountCrud().init();
});
