# wsaa.py - Obtener TA desde AFIP (testing)

import base64
import datetime
import subprocess
import tempfile
from pathlib import Path
from lxml import etree
import requests
from html import unescape

# Rutas a los certificados
CERT_PATH = Path("afip/certs/certificado.crt")
KEY_PATH = Path("afip/certs/clave.privada.pem")
TA_PATH = Path("afip/ta.xml")

# WSAA URL de homologacion
WSAA_URL = "https://wsaahomo.afip.gov.ar/ws/services/LoginCms"

# CUIT del representado (el tuyo)
CUIT = "20000000001"

# Servicio al que queremos acceder
SERVICE = "wsfe"


def ta_valido(path: Path) -> bool:
    if not path.exists():
        return False
    try:
        tree = etree.parse(str(path))
        expiration = tree.findtext("./header/expirationTime")
        if expiration:
            expiration_dt = datetime.datetime.fromisoformat(expiration.replace("Z", "+00:00"))
            return datetime.datetime.now(datetime.timezone.utc) < expiration_dt
    except Exception:
        return False
    return False


def create_login_ticket_request(service: str) -> bytes:
    generation_time = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=10)
    expiration_time = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=10)
    unique_id = int(datetime.datetime.now().timestamp())

    root = etree.Element("loginTicketRequest", version="1.0")
    header = etree.SubElement(root, "header")
    etree.SubElement(header, "uniqueId").text = str(unique_id)
    etree.SubElement(header, "generationTime").text = generation_time.isoformat()
    etree.SubElement(header, "expirationTime").text = expiration_time.isoformat()
    etree.SubElement(root, "service").text = service

    xml_bytes = etree.tostring(root, pretty_print=True, xml_declaration=True, encoding="UTF-8")

    with open("login_ticket.xml", "wb") as f:
        f.write(xml_bytes)

    return xml_bytes


def sign_login_ticket(xml_bytes: bytes) -> bytes:
    with tempfile.NamedTemporaryFile(delete=False, suffix=".xml") as xml_file:
        xml_file.write(xml_bytes)
        xml_file.flush()

        signed_file_path = "signed.cms"

        cmd = [
            "openssl", "smime", "-sign",
            "-signer", str(CERT_PATH),
            "-inkey", str(KEY_PATH),
            "-outform", "DER",
            "-nodetach",
            "-in", xml_file.name,
            "-out", signed_file_path
        ]

        subprocess.run(cmd, check=True)

        with open(signed_file_path, "rb") as f:
            return f.read()


def call_wsaa(signed_cms: bytes) -> str:
    cms_base64 = base64.b64encode(signed_cms).decode("utf-8")
    soap_request = f"""
    <soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
        <soap:Header/>
        <soap:Body>
            <loginCms xmlns="http://wsaa.view.sua.dvadac.desein.afip.gov">
                <in0>{cms_base64}</in0>
            </loginCms>
        </soap:Body>
    </soap:Envelope>
    """
    headers = {"Content-Type": "text/xml; charset=utf-8", "SOAPAction": ""}
    response = requests.post(WSAA_URL, data=soap_request, headers=headers)
    print("WSAA status:", response.status_code)
    print(response.text)
    response.raise_for_status()
    tree = etree.fromstring(response.content)
    return tree.find(".//{http://wsaa.view.sua.dvadac.desein.afip.gov}loginCmsReturn").text


def guardar_ta(xml_base64: str):
    try:
        xml = base64.b64decode(xml_base64).decode("utf-8")
    except UnicodeDecodeError:
        xml = unescape(xml_base64)
    with open(TA_PATH, "w", encoding="utf-8") as f:
        f.write(xml)
    print("TA guardado en afip/ta.xml")


if __name__ == "__main__":
    if ta_valido(TA_PATH):
        print("🟢 TA ya válido. No se genera uno nuevo.")
    else:
        print("Generando LoginTicketRequest...")
        xml_request = create_login_ticket_request(SERVICE)

        print("Firmando...")
        signed = sign_login_ticket(xml_request)

        print("Enviando a WSAA...")
        ta_base64 = call_wsaa(signed)

        print("Guardando TA...")
        guardar_ta(ta_base64)

        print("✅ Login exitoso. TA listo para usar.")