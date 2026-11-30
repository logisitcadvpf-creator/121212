// Pedestal de entrada por hora: lectura RFID de tarjeta maestra (keyboard wedge).
// Movido desde un <script> inline de home/entrada_hora.html. La lógica principal del
// pedestal vive en entrada_hora.js; este módulo solo maneja la tarjeta
// maestra (operador) que abre la barrera sin emitir ticket.
//
// URL inyectada por el template: PEDESTAL_RFID_VALIDATE_URL.

function initPedestalRfid() {
    // Evitar menú contextual (kiosk)
    document.addEventListener('contextmenu', (e) => e.preventDefault());

    const rfidInput = document.getElementById('rfid-input');
    const masterCardView = document.getElementById('master-card-view');
    const welcomeView    = document.getElementById('welcome-view');
    if (!rfidInput) return;

    let isRfidProcessing = false;

    function refocusRfid() {
        rfidInput.value = '';
        rfidInput.focus();
    }

    refocusRfid();
    document.addEventListener('click', refocusRfid);

    rfidInput.addEventListener('keypress', async function (e) {
        if (e.key !== 'Enter') return;
        e.preventDefault();

        const code = rfidInput.value.trim();
        rfidInput.value = '';

        if (!code || code.length < 3) return;
        if (isRfidProcessing) return;
        isRfidProcessing = true;

        try {
            const resp = await fetch(PEDESTAL_RFID_VALIDATE_URL, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ rfid_uid: code, pedestal: PEDESTAL_SLUG })
            });
            const data = await resp.json();

            if (resp.ok && data.success) {
                // Mostrar vista de tarjeta maestra
                if (welcomeView) welcomeView.style.display = 'none';
                if (masterCardView) masterCardView.style.display = 'flex';

                setTimeout(function () {
                    if (masterCardView) masterCardView.style.display = 'none';
                    if (welcomeView) welcomeView.style.display = 'flex';
                    isRfidProcessing = false;
                    refocusRfid();
                }, 4000);
            } else {
                isRfidProcessing = false;
                refocusRfid();
            }
        } catch (err) {
            isRfidProcessing = false;
            refocusRfid();
        }
    });
}

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initPedestalRfid);
} else {
    initPedestalRfid();
}
