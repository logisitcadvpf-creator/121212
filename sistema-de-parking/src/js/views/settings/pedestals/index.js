import $ from "jquery";
import AuthHelpers from "@/helpers/authHelpers";
import Swal from "sweetalert2";
import "datatables.net-bs5";
import "datatables.net-responsive-bs5";

let pedestalTable = null;
let currentEditingId = null;

$(document).ready(() => {
    if (typeof bootstrap === "undefined") {
        console.error("Bootstrap no está cargado");
        return;
    }

    pedestalTable = initDataTable();

    $("#addPedestalBtn").on("click", (e) => {
        e.preventDefault();
        openAddModal();
    });

    $("#pedestalForm").on("submit", handleFormSubmit);
    $("#pedSlug").on("input", updateChannelsPreview);

    $(document).on("click", ".edit-pedestal-btn", handleEdit);
    $(document).on("click", ".delete-pedestal-btn", handleDelete);
});

function initDataTable() {
    return $("#pedestalTable").DataTable({
        language: {
            lengthMenu: "Mostrar _MENU_ por página",
            search: "Buscar:",
            info: "Mostrando _START_ a _END_ de _TOTAL_ pedestales",
            infoEmpty: "Mostrando 0 a 0 de 0 pedestales",
            zeroRecords: "No se encontraron resultados",
            infoFiltered: "(filtrado de un total de _MAX_ pedestales)",
        },
        processing: true,
        serverSide: true,
        responsive: true,
        ajax: {
            url: PEDESTAL_DATATABLE_URL,
            type: "GET",
            beforeSend: (xhr) => {
                const csrf = AuthHelpers.getCsrfToken();
                if (csrf) xhr.setRequestHeader("X-CSRFToken", csrf);
            },
            dataSrc: "data",
        },
        columns: [
            { data: "name", className: "all" },
            { data: "slug", className: "min-sm", render: (s) => `<code>${s}</code>` },
            { data: "kind", className: "min-tablet" },
            { data: "barrier_device_id", className: "min-tablet", render: (v) => `<code>${v}</code>` },
            { data: "printer_station_id", className: "none" },
            { data: "camera_patente", className: "none" },
            {
                data: "is_active",
                className: "min-phone",
                render: (active, type, row) => {
                    const act = active
                        ? '<span class="badge bg-success">Activo</span>'
                        : '<span class="badge bg-secondary">Inactivo</span>';
                    const def = row.is_default ? ' <span class="badge bg-info">Default</span>' : "";
                    return act + def;
                },
            },
            {
                data: "id",
                orderable: false,
                className: "all",
                render: (id) => `
                    <div class="dropdown">
                        <button class="btn btn-sm btn-phoenix-secondary dropdown-toggle" type="button" data-bs-toggle="dropdown">
                            <span class="fas fa-ellipsis-h"></span>
                        </button>
                        <ul class="dropdown-menu">
                            <li><a class="dropdown-item edit-pedestal-btn" href="#" data-pedestal-id="${id}">
                                <span class="fas fa-edit me-2"></span>Editar
                            </a></li>
                            <li><hr class="dropdown-divider"></li>
                            <li><a class="dropdown-item text-danger delete-pedestal-btn" href="#" data-pedestal-id="${id}">
                                <span class="fas fa-trash me-2"></span>Eliminar
                            </a></li>
                        </ul>
                    </div>
                `,
            },
        ],
    });
}

function updateChannelsPreview() {
    const slug = ($("#pedSlug").val() || "").trim();
    if (!slug) {
        $("#pedChannelsInfo").hide();
        return;
    }
    $("#chEvents").text(`pedestal:${slug}:events`);
    $("#chBarrierEvent").text(`pedestal:${slug}:barrier_event`);
    $("#chLatest").text(`pedestal:${slug}:latest_detection`);
    $("#pedChannelsInfo").show();
}

function openAddModal() {
    currentEditingId = null;
    $("#pedestalModalLabel").text("Agregar Pedestal");
    $("#pedestalForm")[0].reset();
    $("#pedestalId").val("");
    $("#pedRelay").val("R1");
    $("#pedBarrierChannel").val("barrier:command");
    $("#pedActive").prop("checked", true);
    $("#pedChannelsInfo").hide();

    new bootstrap.Modal(document.getElementById("pedestalModal")).show();
}

async function openEditModal(id) {
    currentEditingId = id;
    $("#pedestalModalLabel").text("Editar Pedestal");

    try {
        const response = await AuthHelpers.fetchWithCSRF(`${PEDESTAL_API_BASE}${id}/`, { method: "GET" });
        if (!response.ok) throw new Error("No se pudo cargar el pedestal");
        const ped = await response.json();

        $("#pedestalId").val(ped.id);
        $("#pedName").val(ped.name);
        $("#pedSlug").val(ped.slug);
        $("#pedKind").val(ped.kind);
        $("#pedActive").prop("checked", ped.is_active);
        $("#pedDefault").prop("checked", ped.is_default);
        $("#pedBarrierDevice").val(ped.barrier_device_id);
        $("#pedBarrierDeviceExit").val(ped.barrier_device_id_exit || "");
        $("#pedRelay").val(ped.barrier_relay || "R1");
        $("#pedBarrierChannel").val(ped.barrier_command_channel || "barrier:command");
        $("#pedPrinter").val(ped.printer_station_id || "");
        $("#pedCamPatente").val(ped.camera_patente || "");
        $("#pedCamCategoria").val(ped.camera_categoria || "");
        updateChannelsPreview();

        new bootstrap.Modal(document.getElementById("pedestalModal")).show();
    } catch (error) {
        console.error("Error loading pedestal:", error);
        Swal.fire({ icon: "error", title: "Error", text: "Error al cargar el pedestal" });
    }
}

async function handleFormSubmit(e) {
    e.preventDefault();

    const formData = {
        name: $("#pedName").val(),
        slug: $("#pedSlug").val(),
        kind: $("#pedKind").val(),
        is_active: $("#pedActive").is(":checked"),
        is_default: $("#pedDefault").is(":checked"),
        barrier_device_id: $("#pedBarrierDevice").val(),
        barrier_device_id_exit: $("#pedBarrierDeviceExit").val() || "",
        barrier_relay: $("#pedRelay").val() || "R1",
        barrier_command_channel: $("#pedBarrierChannel").val() || "barrier:command",
        printer_station_id: $("#pedPrinter").val() || "",
        camera_patente: $("#pedCamPatente").val() || "",
        camera_categoria: $("#pedCamCategoria").val() || "",
    };

    const url = currentEditingId ? `${PEDESTAL_API_BASE}${currentEditingId}/update/` : PEDESTAL_CREATE_URL;
    const method = currentEditingId ? "PUT" : "POST";

    try {
        const response = await AuthHelpers.fetchWithCSRF(url, {
            method,
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(formData),
        });
        const data = await response.json();

        if (response.ok) {
            Swal.fire({ icon: "success", title: "Éxito", text: data.message, timer: 2000, showConfirmButton: false });
            bootstrap.Modal.getInstance(document.getElementById("pedestalModal")).hide();
            if (pedestalTable) pedestalTable.ajax.reload(null, false);
        } else {
            let errorMessage = data.message || "Error al guardar el pedestal";
            if (data.errors) {
                errorMessage += "\n\n" + Object.entries(data.errors)
                    .map(([field, errors]) => `${field}: ${Array.isArray(errors) ? errors.join(", ") : errors}`)
                    .join("\n");
            }
            Swal.fire({ icon: "error", title: "Error", text: errorMessage });
        }
    } catch (error) {
        console.error("Error saving pedestal:", error);
        Swal.fire({ icon: "error", title: "Error", text: "Error al guardar el pedestal" });
    }
}

function handleEdit(e) {
    e.preventDefault();
    openEditModal($(this).data("pedestal-id"));
}

async function handleDelete(e) {
    e.preventDefault();
    const id = $(this).data("pedestal-id");

    const result = await Swal.fire({
        title: "¿Eliminar pedestal?",
        text: "Esta acción no se puede deshacer",
        icon: "warning",
        showCancelButton: true,
        confirmButtonColor: "#d33",
        cancelButtonColor: "#3085d6",
        confirmButtonText: "Sí, eliminar",
        cancelButtonText: "Cancelar",
    });

    if (!result.isConfirmed) return;

    try {
        const response = await AuthHelpers.fetchWithCSRF(`${PEDESTAL_API_BASE}${id}/delete/`, { method: "DELETE" });
        const data = await response.json();
        if (response.ok) {
            Swal.fire({ icon: "success", title: "Eliminado", text: data.message, timer: 2000, showConfirmButton: false });
            if (pedestalTable) pedestalTable.ajax.reload(null, false);
        } else {
            Swal.fire({ icon: "error", title: "Error", text: data.message || "Error al eliminar" });
        }
    } catch (error) {
        console.error("Error deleting pedestal:", error);
        Swal.fire({ icon: "error", title: "Error", text: "Error al eliminar el pedestal" });
    }
}
