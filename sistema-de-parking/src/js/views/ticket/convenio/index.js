// Página del convenio (#11): el personal del convenio (ej. una universidad) marca tickets
// con su descuento desde el celular. Busca por número o leyendo el QR del ticket.
//
// QR: con página segura (HTTPS o localhost) usa la cámara en vivo (getUserMedia
// + jsQR). Por HTTP el navegador no da la cámara en vivo: se abre la cámara del
// teléfono con <input type=file capture> y se lee la foto con jsQR.
//
// Todo dato del servidor se muestra con textContent (nunca innerHTML).
// Sintaxis conservadora (sin ?. ni ??) para celulares con navegadores viejos.

(function () {
    "use strict";

    var configEl = document.getElementById("convenio-config");
    var form = document.getElementById("convenio-form");
    if (!configEl || !form) {
        return; // usuario sin descuento: la página solo muestra el aviso
    }
    var CONFIG = JSON.parse(configEl.textContent);
    var URLS = CONFIG.urls;

    var inputNumero = document.getElementById("convenio-numero");
    var btnEscanear = document.getElementById("convenio-escanear");
    var inputFoto = document.getElementById("convenio-foto");
    var camara = document.getElementById("convenio-camara");
    var video = document.getElementById("convenio-video");
    var btnCancelarCamara = document.getElementById("convenio-cancelar-camara");
    var canvas = document.getElementById("convenio-canvas");
    var mensaje = document.getElementById("convenio-mensaje");
    var opciones = document.getElementById("convenio-opciones");
    var resultado = document.getElementById("convenio-resultado");
    var marcados = document.getElementById("convenio-marcados");

    var stream = null;
    var escaneoTimer = null;
    var ocupado = false;
    var usarFoto = false; // true si la cámara en vivo falló: se usa la foto

    // ---------------------------------------------------------------- utilidades
    function csrfToken() {
        var el = document.querySelector("input[name=csrfmiddlewaretoken]");
        if (el && el.value) {
            return el.value;
        }
        var m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
        return m ? decodeURIComponent(m[1]) : "";
    }

    function el(tag, className, text) {
        var node = document.createElement(tag);
        if (className) {
            node.className = className;
        }
        if (text !== undefined && text !== null) {
            node.textContent = String(text);
        }
        return node;
    }

    function limpiar(node) {
        while (node.firstChild) {
            node.removeChild(node.firstChild);
        }
    }

    function mostrarMensaje(texto, tipo) {
        if (!texto) {
            mensaje.className = "alert d-none";
            mensaje.textContent = "";
            return;
        }
        mensaje.className = "alert alert-" + (tipo || "info");
        mensaje.textContent = texto;
    }

    function pedirJSON(url, opciones_) {
        var opts = opciones_ || {};
        opts.credentials = "same-origin";
        opts.headers = opts.headers || {};
        opts.headers["Accept"] = "application/json";
        return fetch(url, opts).then(function (resp) {
            if (resp.redirected && resp.url.indexOf("/login") !== -1) {
                window.location.href = resp.url;
                throw new Error("La sesión venció. Volvé a ingresar.");
            }
            return resp.json().catch(function () {
                return { success: false, message: "Respuesta inesperada del servidor (" + resp.status + ")." };
            }).then(function (data) {
                data._status = resp.status;
                return data;
            });
        });
    }

    function postJSON(url, body) {
        return pedirJSON(url, {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
            body: JSON.stringify(body)
        });
    }

    // ---------------------------------------------------------------- ticket
    function renderTicket(t) {
        limpiar(resultado);
        if (!t) {
            return;
        }
        var card = el("div", "card");
        var body = el("div", "card-body");
        card.appendChild(body);

        body.appendChild(el("div", "convenio-ticket-num mb-2", t.ticket_number));
        var datos = el("div", "mb-3");
        datos.appendChild(el("div", null, "Ingreso: " + (t.entry_time || "-")));
        datos.appendChild(el("div", null, "Patente: " + (t.license_plate || "sin patente")));
        datos.appendChild(el("div", null, "Estado: " + t.status_display));
        body.appendChild(datos);

        if (t.status !== "OPEN") {
            body.appendChild(el("div", "alert alert-warning mb-0",
                "Este ticket no está abierto (" + t.status_display + "): no se puede marcar."));
        } else if (t.premarked_label && !t.premarked_es_mio) {
            body.appendChild(el("div", "alert alert-warning mb-0",
                "Este ticket ya tiene pre-marcado el descuento " + t.premarked_label + ". No se puede cambiar desde acá."));
        } else if (t.premarked_es_mio) {
            body.appendChild(el("div", "alert alert-success",
                "Descuento " + t.premarked_label + " aplicado."));
        }

        if (t.puede_marcar) {
            var btnMarcar = el("button", "btn btn-success btn-lg w-100", "Aplicar descuento " + CONFIG.discount_label);
            btnMarcar.type = "button";
            btnMarcar.addEventListener("click", function () { marcar(t.id, btnMarcar); });
            body.appendChild(btnMarcar);
        }
        if (t.puede_deshacer) {
            var btnDeshacer = el("button", "btn btn-outline-danger w-100", "Deshacer");
            btnDeshacer.type = "button";
            btnDeshacer.addEventListener("click", function () { desmarcar(t.id, btnDeshacer); });
            body.appendChild(btnDeshacer);
        }
        resultado.appendChild(card);
    }

    function renderOpciones(lista) {
        limpiar(opciones);
        lista.forEach(function (t) {
            var item = el("button", "list-group-item list-group-item-action convenio-opcion");
            item.type = "button";
            item.appendChild(el("div", "fw-bold", t.ticket_number));
            var detalle = "Ingreso " + (t.entry_time || "-") + " · " + (t.license_plate || "sin patente");
            if (t.status !== "OPEN") {
                detalle += " · " + t.status_display;
            }
            item.appendChild(el("small", "text-body-tertiary", detalle));
            item.addEventListener("click", function () {
                limpiar(opciones);
                mostrarMensaje("");
                renderTicket(t);
            });
            opciones.appendChild(item);
        });
    }

    function buscar(texto) {
        texto = (texto || "").trim();
        limpiar(opciones);
        limpiar(resultado);
        if (!texto) {
            mostrarMensaje("Escribí el número del ticket.", "warning");
            return;
        }
        mostrarMensaje("Buscando…", "info");
        pedirJSON(URLS.buscar + "?q=" + encodeURIComponent(texto)).then(function (data) {
            if (!data.success) {
                mostrarMensaje(data.message || "No se pudo buscar.", "danger");
                return;
            }
            var lista = data.results || [];
            if (lista.length === 0) {
                mostrarMensaje(data.message || "No se encontró ningún ticket con ese número.", "warning");
            } else if (lista.length === 1) {
                mostrarMensaje("");
                renderTicket(lista[0]);
            } else {
                mostrarMensaje("Hay varios tickets de hoy con ese número. Elegí el correcto:", "info");
                renderOpciones(lista);
            }
        }).catch(function (err) {
            mostrarMensaje(err.message || "No se pudo conectar con el servidor.", "danger");
        });
    }

    function accion(url, ticketId, boton) {
        if (ocupado) {
            return;
        }
        ocupado = true;
        boton.disabled = true;
        postJSON(url, { ticket_id: ticketId }).then(function (data) {
            mostrarMensaje(data.message || "", data.success ? "success" : "danger");
            if (data.ticket) {
                renderTicket(data.ticket);
            }
            cargarMarcados();
        }).catch(function (err) {
            mostrarMensaje(err.message || "No se pudo conectar con el servidor.", "danger");
        }).then(function () {
            ocupado = false;
            boton.disabled = false;
        });
    }

    function marcar(ticketId, boton) {
        accion(URLS.mark, ticketId, boton);
    }

    function desmarcar(ticketId, boton) {
        accion(URLS.unmark, ticketId, boton);
    }

    // ---------------------------------------------------------------- marcados hoy
    function cargarMarcados() {
        pedirJSON(URLS.marcados).then(function (data) {
            limpiar(marcados);
            var lista = (data && data.results) || [];
            if (!lista.length) {
                marcados.appendChild(el("div", "card-body text-body-tertiary", "Todavía no marcaste tickets hoy."));
                return;
            }
            lista.forEach(function (t) {
                var fila = el("div", "card-body py-2 d-flex align-items-center justify-content-between convenio-marcado");
                var info = el("div");
                info.appendChild(el("div", "fw-bold", t.ticket_number));
                info.appendChild(el("small", "text-body-tertiary",
                    (t.license_plate || "sin patente") + " · " + t.status_display));
                fila.appendChild(info);
                if (t.puede_deshacer) {
                    var btn = el("button", "btn btn-sm btn-outline-danger", "Deshacer");
                    btn.type = "button";
                    btn.addEventListener("click", function () { desmarcar(t.id, btn); });
                    fila.appendChild(btn);
                }
                marcados.appendChild(fila);
            });
        }).catch(function () {
            limpiar(marcados);
            marcados.appendChild(el("div", "card-body text-danger", "No se pudo cargar la lista."));
        });
    }

    // ---------------------------------------------------------------- QR
    function textoDelQR(data) {
        // El QR del ticket trae el número (ej. T2611110042). Si trae otra cosa, se busca tal cual.
        var m = String(data || "").toUpperCase().match(/T\d{7,}/);
        return m ? m[0] : String(data || "").trim();
    }

    function leerQRDeCanvas(ancho, alto, intentos) {
        var ctx = canvas.getContext("2d");
        var img = ctx.getImageData(0, 0, ancho, alto);
        return window.jsQR(img.data, ancho, alto, { inversionAttempts: intentos });
    }

    function qrLeido(data) {
        var numero = textoDelQR(data);
        inputNumero.value = numero;
        buscar(numero);
    }

    function detenerCamara() {
        if (escaneoTimer) {
            clearTimeout(escaneoTimer);
            escaneoTimer = null;
        }
        if (stream) {
            stream.getTracks().forEach(function (track) { track.stop(); });
            stream = null;
        }
        video.srcObject = null;
        camara.hidden = true;
    }

    function escanearFrame() {
        if (!stream) {
            return;
        }
        if (video.readyState >= 2 && video.videoWidth) {
            var escala = Math.min(1, 800 / video.videoWidth);
            var w = Math.round(video.videoWidth * escala);
            var h = Math.round(video.videoHeight * escala);
            canvas.width = w;
            canvas.height = h;
            canvas.getContext("2d").drawImage(video, 0, 0, w, h);
            var code = leerQRDeCanvas(w, h, "dontInvert");
            if (code && code.data) {
                detenerCamara();
                qrLeido(code.data);
                return;
            }
        }
        escaneoTimer = setTimeout(escanearFrame, 250);
    }

    function camaraEnVivo() {
        mostrarMensaje("Apuntá la cámara al QR del ticket.", "info");
        limpiar(opciones);
        limpiar(resultado);
        navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" }, audio: false })
            .then(function (s) {
                stream = s;
                video.srcObject = s;
                camara.hidden = false;
                var p = video.play();
                if (p && p.catch) {
                    p.catch(function () { /* algunos navegadores ya reproducen solos */ });
                }
                escanearFrame();
            })
            .catch(function () {
                // Sin permiso o sin cámara en vivo: la próxima vez, con una foto.
                // (No se abre la foto acá: el navegador lo bloquea fuera de un toque.)
                usarFoto = true;
                mostrarMensaje("No se pudo abrir la cámara en vivo. Tocá \"Escanear QR\" de nuevo para sacarle una foto al QR.", "warning");
            });
    }

    function leerFoto(file) {
        if (!file) {
            return;
        }
        mostrarMensaje("Leyendo el QR…", "info");
        var url = URL.createObjectURL(file);
        var img = new Image();
        img.onload = function () {
            var lado = Math.max(img.naturalWidth, img.naturalHeight);
            var escala = Math.min(1, 1280 / lado);
            var w = Math.round(img.naturalWidth * escala);
            var h = Math.round(img.naturalHeight * escala);
            canvas.width = w;
            canvas.height = h;
            canvas.getContext("2d").drawImage(img, 0, 0, w, h);
            URL.revokeObjectURL(url);
            var code = leerQRDeCanvas(w, h, "attemptBoth");
            if (code && code.data) {
                qrLeido(code.data);
            } else {
                mostrarMensaje("No se pudo leer el QR. Probá de nuevo más cerca y con buena luz, o escribí el número.", "warning");
            }
        };
        img.onerror = function () {
            URL.revokeObjectURL(url);
            mostrarMensaje("No se pudo abrir la foto. Probá de nuevo o escribí el número.", "danger");
        };
        img.src = url;
    }

    // ---------------------------------------------------------------- eventos
    form.addEventListener("submit", function (ev) {
        ev.preventDefault();
        detenerCamara();
        buscar(inputNumero.value);
    });

    btnEscanear.addEventListener("click", function () {
        if (typeof window.jsQR !== "function") {
            mostrarMensaje("No se pudo cargar el lector de QR. Escribí el número.", "danger");
            return;
        }
        var enVivo = !usarFoto && window.isSecureContext && navigator.mediaDevices && navigator.mediaDevices.getUserMedia;
        if (enVivo) {
            camaraEnVivo();
        } else {
            inputFoto.click();
        }
    });

    btnCancelarCamara.addEventListener("click", function () {
        detenerCamara();
        mostrarMensaje("");
    });

    inputFoto.addEventListener("change", function () {
        var file = inputFoto.files && inputFoto.files[0];
        leerFoto(file);
        inputFoto.value = ""; // permite volver a sacar otra foto
    });

    window.addEventListener("pagehide", detenerCamara);

    cargarMarcados();
})();
