// Vista Sistema OCR: estado del OCR + CRUD de roles y cámaras.
//
// Las URLs llegan como constantes globales definidas en un <script> inline del
// template (settings/ocr/index.html) — único JS permitido inline. Los datos
// iniciales (roles/cámaras existentes y opciones de rol) llegan vía json_script.
import AuthHelpers from "@/helpers/authHelpers";
import SweetAlerts from "@/helpers/sweetAlerts";

const readJson = (id, fallback) => {
    const el = document.getElementById(id);
    if (!el) return fallback;
    try { return JSON.parse(el.textContent); } catch { return fallback; }
};

const escapeAttr = (s) => String(s || "").replace(/"/g, "&quot;");

document.addEventListener("DOMContentLoaded", () => {
    const roleChoices = readJson("roleChoices", []);
    const existingCameras = readJson("existingCameras", []);
    const existingRoles = readJson("existingRoles", []);

    initRoles(existingRoles);
    initCameras(existingCameras, roleChoices);
    initStatus();

    // Botones "Cancelar" → recargar (sin onclick inline en el HTML)
    document.querySelectorAll(".js-reload").forEach((btn) =>
        btn.addEventListener("click", () => window.location.reload()));
});

// ───────────────────────────── Roles (catálogo) ─────────────────────────────

function initRoles(existingRoles) {
    const tbody = document.getElementById("rolesTbody");

    const addRoleRow = (role = {}) => {
        const sys = !!role.is_system;
        const tr = document.createElement("tr");
        tr.dataset.key = role.key || "";
        tr.dataset.system = sys ? "1" : "0";
        tr.innerHTML = `
            <td><input class="form-control form-control-sm js-rlabel" type="text" value="${escapeAttr(role.label)}" placeholder="nombre visible" /></td>
            <td><code class="js-rkey">${role.key || "(se genera)"}</code></td>
            <td class="text-center"><div class="form-check form-switch d-inline-block"><input class="form-check-input js-ractive" type="checkbox" ${role.is_active === false ? "" : "checked"} /></div></td>
            <td><input class="form-control form-control-sm js-rdesc" type="text" value="${escapeAttr(role.description)}" placeholder="opcional" /></td>
            <td class="text-center">${sys
                ? '<span class="badge bg-info-subtle text-info-emphasis">Sistema</span>'
                : '<span class="badge bg-secondary-subtle text-secondary-emphasis">Propio</span>'}</td>
            <td class="text-end">${sys
                ? ""
                : '<button type="button" class="btn btn-sm btn-outline-danger js-rremove"><span class="fas fa-trash"></span></button>'}</td>`;
        tbody.appendChild(tr);
        const rm = tr.querySelector(".js-rremove");
        if (rm) rm.addEventListener("click", () => tr.remove());
        return tr;
    };

    const collectRoles = () =>
        Array.from(tbody.querySelectorAll("tr")).map((tr) => ({
            key: tr.dataset.key,
            label: tr.querySelector(".js-rlabel").value.trim(),
            is_active: tr.querySelector(".js-ractive").checked,
            description: tr.querySelector(".js-rdesc").value.trim(),
            is_system: tr.dataset.system === "1",
        }));

    existingRoles.forEach(addRoleRow);

    document.getElementById("addRoleBtn").addEventListener("click", () => {
        addRoleRow({}).querySelector(".js-rlabel").focus();
    });

    document.getElementById("saveRolesBtn").addEventListener("click", async () => {
        const roles = collectRoles();
        if (roles.some((r) => !r.label)) {
            SweetAlerts.error("Falta un nombre", "Hay un rol sin nombre.");
            return;
        }
        try {
            const res = await AuthHelpers.fetchWithCSRF(OCR_ROLES_SAVE_URL, {
                method: "POST",
                body: JSON.stringify({ roles }),
            });
            const data = await res.json();
            if (data.success) {
                await SweetAlerts.success("Guardado", `${data.count} roles guardados.`);
                window.location.reload();
            } else {
                SweetAlerts.error("Error", data.error || "No se pudieron guardar los roles.");
            }
        } catch (e) {
            console.error("Error guardando roles:", e);
            SweetAlerts.error("Error", "Error de red al guardar los roles.");
        }
    });
}

// ───────────────────────────── Cámaras (CRUD) ───────────────────────────────

function initCameras(existingCameras, roleChoices) {
    const tbody = document.getElementById("camerasTbody");
    const emptyMsg = document.getElementById("camerasEmpty");

    const roleSelect = (selected) => {
        const opts = roleChoices
            .map(([val, label]) => `<option value="${val}"${val === (selected || "") ? " selected" : ""}>${label}</option>`)
            .join("");
        return `<select class="form-select form-select-sm js-role">${opts}</select>`;
    };

    const refreshEmpty = () => {
        emptyMsg.classList.toggle("d-none", tbody.querySelectorAll("tr").length > 0);
    };

    const addRow = (cam = {}) => {
        const tr = document.createElement("tr");
        tr.innerHTML = `
            <td><input class="form-control form-control-sm js-name" list="ocrCamerasList" type="text" value="${escapeAttr(cam.name)}" placeholder="nombre exacto" /></td>
            <td>${roleSelect(cam.role)}</td>
            <td class="text-center"><div class="form-check form-switch d-inline-block"><input class="form-check-input js-active" type="checkbox" ${cam.is_active === false ? "" : "checked"} /></div></td>
            <td><input class="form-control form-control-sm js-desc" type="text" value="${escapeAttr(cam.description)}" placeholder="opcional" /></td>
            <td class="text-end"><button type="button" class="btn btn-sm btn-outline-danger js-remove"><span class="fas fa-trash"></span></button></td>`;
        tbody.appendChild(tr);
        tr.querySelector(".js-remove").addEventListener("click", () => { tr.remove(); refreshEmpty(); });
        refreshEmpty();
        return tr;
    };

    const collectCameras = () =>
        Array.from(tbody.querySelectorAll("tr")).map((tr) => ({
            name: tr.querySelector(".js-name").value.trim(),
            role: tr.querySelector(".js-role").value,
            is_active: tr.querySelector(".js-active").checked,
            description: tr.querySelector(".js-desc").value.trim(),
        }));

    existingCameras.forEach(addRow);
    refreshEmpty();

    document.getElementById("addCameraBtn").addEventListener("click", () => {
        addRow({}).querySelector(".js-name").focus();
    });

    document.querySelectorAll(".js-quick-add").forEach((btn) => {
        btn.addEventListener("click", () => {
            const name = btn.dataset.name;
            const exists = collectCameras().some((c) => c.name.toLowerCase() === name.toLowerCase());
            if (exists) {
                // Ya está en la lista: resaltar la fila existente, sin agregar duplicado.
                const row = Array.from(tbody.querySelectorAll(".js-name"))
                    .find((i) => i.value.trim().toLowerCase() === name.toLowerCase());
                if (row) {
                    row.closest("tr").scrollIntoView({ behavior: "smooth", block: "center" });
                    row.classList.add("is-valid");
                    setTimeout(() => row.classList.remove("is-valid"), 1200);
                }
                return;
            }
            addRow({ name }).scrollIntoView({ behavior: "smooth", block: "center" });
        });
    });

    document.getElementById("saveCamerasBtn").addEventListener("click", async () => {
        const cameras = collectCameras();
        const names = cameras.map((c) => c.name.toLowerCase());
        if (names.some((n) => !n)) {
            SweetAlerts.error("Falta un nombre", "Hay una cámara sin nombre.");
            return;
        }
        if (new Set(names).size !== names.length) {
            SweetAlerts.error("Nombre repetido", "Hay cámaras con nombre repetido.");
            return;
        }
        try {
            const res = await AuthHelpers.fetchWithCSRF(OCR_CAMERAS_SAVE_URL, {
                method: "POST",
                body: JSON.stringify({ cameras }),
            });
            const data = await res.json();
            if (data.success) {
                await SweetAlerts.success("Guardado", `${data.count} cámaras guardadas.`);
                window.location.reload();
            } else {
                SweetAlerts.error("Error", data.error || "No se pudieron guardar las cámaras.");
            }
        } catch (e) {
            console.error("Error guardando cámaras:", e);
            SweetAlerts.error("Error", "Error de red al guardar las cámaras.");
        }
    });
}

// ───────────────────────────── Estado del OCR ───────────────────────────────

function initStatus() {
    const badge = document.getElementById("ocrStatusBadge");
    const heartbeat = document.getElementById("ocrLastHeartbeat");

    const refresh = async () => {
        try {
            const res = await fetch(OCR_STATUS_URL, { headers: { "X-Requested-With": "XMLHttpRequest" }, credentials: "include" });
            const data = await res.json();
            if (data.is_connected) {
                badge.className = "badge bg-success";
                badge.textContent = "Conectado";
            } else {
                badge.className = "badge bg-danger";
                badge.textContent = "Desconectado";
            }
            heartbeat.textContent = data.last_heartbeat ? new Date(data.last_heartbeat).toLocaleString() : "-";
        } catch {
            badge.className = "badge bg-secondary";
            badge.textContent = "Sin datos";
        }
    };

    refresh();
    setInterval(refresh, 10000);
}
