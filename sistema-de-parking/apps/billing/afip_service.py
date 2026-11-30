"""
Servicio AFIP para Django — WSAA + WSFE
=========================================

Wrappea los módulos standalone de afip/wsaa.py y afip/wsfe.py
con configuración dinámica desde django.conf.settings.
"""

import base64
import datetime
import json
import logging
import random
from decimal import Decimal
from pathlib import Path

import ssl

import requests
import urllib3
from requests.adapters import HTTPAdapter
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.serialization import pkcs7
from django.conf import settings
from lxml import etree

logger = logging.getLogger(__name__)


class _LegacySSLAdapter(HTTPAdapter):
    """Permite conectar a servidores AFIP con DH keys pequeñas (legado)."""
    def init_poolmanager(self, *args, **kwargs):
        ctx = ssl.create_default_context()
        ctx.set_ciphers('DEFAULT@SECLEVEL=1')
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        kwargs['ssl_context'] = ctx
        return super().init_poolmanager(*args, **kwargs)


def _afip_session() -> requests.Session:
    s = requests.Session()
    s.mount('https://', _LegacySSLAdapter())
    return s


# ─── Mock AFIP (desarrollo sin certificados) ──────────────────────────────────

# Contador en memoria por (cbte_tipo, pv) para que los números sean consecutivos
_mock_counters: dict = {}

def _mock_cae(cbte_tipo: int, pv: int) -> dict:
    """Genera un CAE falso para testing local. No llama a AFIP."""
    key = (cbte_tipo, pv)
    _mock_counters[key] = _mock_counters.get(key, 1000) + 1
    number = _mock_counters[key]

    # CAE ficticio: 14 dígitos numéricos (mismo formato que AFIP real)
    fake_cae = str(random.randint(10000000000000, 99999999999999))
    expiry   = datetime.date.today() + datetime.timedelta(days=10)

    logger.warning(f'[AFIP MOCK] CAE simulado {fake_cae} para cbte_tipo={cbte_tipo} pv={pv} nro={number}')
    return {'number': number, 'cae': fake_cae, 'cae_expiry': expiry}


def _get_setting(name, default=None):
    return getattr(settings, name, default)


def _fiscal_config():
    """Devuelve el singleton FiscalConfig o None si no está disponible (BD/tabla)."""
    try:
        from .models import FiscalConfig
        return FiscalConfig.load()
    except Exception:
        return None


class AFIPAuthError(Exception):
    pass


class AFIPRequestError(Exception):
    pass


class AFIPService:
    """
    Servicio que integra WSAA (autenticación) + WSFE (facturación electrónica).

    Uso:
        svc = AFIPService()
        cae_info = svc.solicitar_cae(
            cbte_tipo=83, pv=4,
            doc_tipo=99, doc_nro='0',
            imp_total=Decimal('150.00'),
            imp_neto=Decimal('150.00'),
            imp_iva=Decimal('0.00'),
            fecha='20260307',
        )
        # cae_info = {'cae': '...', 'cae_expiry': date, 'number': int}
    """

    def __init__(self):
        # Config dinámica: FiscalConfig (panel) tiene prioridad; settings/.env es fallback.
        cfg = _fiscal_config()

        self.cuit = (getattr(cfg, 'cuit', '') or _get_setting('AFIP_CUIT', '')).replace('-', '')
        self.pv_default = getattr(cfg, 'punto_venta', None) or _get_setting('AFIP_PV', 1)

        cert_file = getattr(cfg, 'cert_file', None) if cfg else None
        key_file = getattr(cfg, 'key_file', None) if cfg else None
        self.cert_path = Path(cert_file.path) if cert_file else Path(_get_setting('AFIP_CERT_PATH', 'afip/certs/certificado.crt'))
        self.key_path = Path(key_file.path) if key_file else Path(_get_setting('AFIP_KEY_PATH', 'afip/certs/clave.privada.pem'))
        self.ta_path = Path(_get_setting('AFIP_TA_PATH', 'afip/ta.xml'))

        self.mock = bool(getattr(cfg, 'mock_mode', False)) or bool(_get_setting('AFIP_MOCK', False))

        env = (getattr(cfg, 'environment', None) or _get_setting('AFIP_ENV', 'homo'))

        if env == 'prod':
            self.wsaa_url = 'https://wsaa.afip.gov.ar/ws/services/LoginCms'
            self.wsfe_url = 'https://servicios1.afip.gov.ar/wsfev1/service.asmx'
        else:
            self.wsaa_url = 'https://wsaahomo.afip.gov.ar/ws/services/LoginCms'
            self.wsfe_url = 'https://wswhomo.afip.gov.ar/wsfev1/service.asmx'

    # ------------------------------------------------------------------
    # WSAA — Autenticación
    # ------------------------------------------------------------------

    def _ta_valido(self) -> bool:
        if not self.ta_path.exists():
            return False
        try:
            tree = etree.parse(str(self.ta_path))
            expiration = tree.findtext('./header/expirationTime')
            if expiration:
                exp_dt = datetime.datetime.fromisoformat(expiration.replace('Z', '+00:00'))
                return datetime.datetime.now(datetime.timezone.utc) < exp_dt
        except Exception:
            pass
        return False

    def _create_login_ticket(self) -> bytes:
        now = datetime.datetime.now(datetime.timezone.utc)
        root = etree.Element('loginTicketRequest', version='1.0')
        header = etree.SubElement(root, 'header')
        etree.SubElement(header, 'uniqueId').text = str(int(now.timestamp()))
        etree.SubElement(header, 'generationTime').text = (now - datetime.timedelta(minutes=10)).isoformat()
        etree.SubElement(header, 'expirationTime').text = (now + datetime.timedelta(minutes=10)).isoformat()
        etree.SubElement(root, 'service').text = 'wsfe'
        return etree.tostring(root, pretty_print=True, xml_declaration=True, encoding='UTF-8')

    def _sign_ticket(self, xml_bytes: bytes) -> bytes:
        with open(self.cert_path, 'rb') as f:
            cert = x509.load_pem_x509_certificate(f.read())
        with open(self.key_path, 'rb') as f:
            key = serialization.load_pem_private_key(f.read(), password=None)
        return (
            pkcs7.PKCS7SignatureBuilder()
            .set_data(xml_bytes)
            .add_signer(cert, key, hashes.SHA256())
            .sign(serialization.Encoding.DER, [])
        )

    def _call_wsaa(self, signed_cms: bytes) -> str:
        cms_b64 = base64.b64encode(signed_cms).decode('utf-8')
        soap = f"""<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
<soap:Header/>
<soap:Body>
  <loginCms xmlns="http://wsaa.view.sua.dvadac.desein.afip.gov">
    <in0>{cms_b64}</in0>
  </loginCms>
</soap:Body>
</soap:Envelope>"""
        resp = _afip_session().post(self.wsaa_url, data=soap, headers={'Content-Type': 'text/xml; charset=utf-8', 'SOAPAction': ''}, timeout=30)
        if not resp.ok:
            raise AFIPAuthError(f'WSAA HTTP {resp.status_code}: {resp.text[:500]}')
        tree = etree.fromstring(resp.content)
        return tree.find('.//{http://wsaa.view.sua.dvadac.desein.afip.gov}loginCmsReturn').text

    def _guardar_ta(self, xml_b64: str):
        try:
            xml = base64.b64decode(xml_b64).decode('utf-8')
        except Exception:
            from html import unescape
            xml = unescape(xml_b64)
        self.ta_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.ta_path, 'w', encoding='utf-8') as f:
            f.write(xml)

    def _get_token_sign(self) -> tuple[str, str]:
        if not self._ta_valido():
            logger.info('AFIP: TA inválido o expirado, renovando...')
            xml_req = self._create_login_ticket()
            signed = self._sign_ticket(xml_req)
            ta_b64 = self._call_wsaa(signed)
            self._guardar_ta(ta_b64)
            logger.info('AFIP: TA renovado correctamente')

        tree = etree.parse(str(self.ta_path))
        token = tree.findtext('./credentials/token')
        sign = tree.findtext('./credentials/sign')
        return token, sign

    # ------------------------------------------------------------------
    # WSFE — Facturación
    # ------------------------------------------------------------------

    NS_SOAPENV = 'http://schemas.xmlsoap.org/soap/envelope/'
    NS_FE = 'http://ar.gov.afip.dif.FEV1/'

    def _build_auth(self, token: str, sign: str):
        auth = etree.Element(etree.QName(self.NS_FE, 'Auth'))
        etree.SubElement(auth, etree.QName(self.NS_FE, 'Token')).text = token
        etree.SubElement(auth, etree.QName(self.NS_FE, 'Sign')).text = sign
        etree.SubElement(auth, etree.QName(self.NS_FE, 'Cuit')).text = self.cuit
        return auth

    def _call_wsfe(self, soap_body_xml: bytes, action: str = '') -> etree._Element:
        headers = {
            'Content-Type': 'text/xml; charset=utf-8',
            'SOAPAction': f'http://ar.gov.afip.dif.FEV1/{action}',
        }
        resp = _afip_session().post(self.wsfe_url, data=soap_body_xml, headers=headers, timeout=30)
        if not resp.ok:
            raise AFIPRequestError(f'WSFE HTTP {resp.status_code}: {resp.text[:800]}')
        return etree.fromstring(resp.content)

    def get_last_cbte(self, cbte_tipo: int, pv: int) -> int:
        """Obtiene el último número autorizado para un tipo y punto de venta."""
        token, sign = self._get_token_sign()

        envelope = etree.Element(etree.QName(self.NS_SOAPENV, 'Envelope'),
                                 nsmap={'soapenv': self.NS_SOAPENV, 'fe': self.NS_FE})
        etree.SubElement(envelope, etree.QName(self.NS_SOAPENV, 'Header'))
        body = etree.SubElement(envelope, etree.QName(self.NS_SOAPENV, 'Body'))
        req = etree.SubElement(body, etree.QName(self.NS_FE, 'FECompUltimoAutorizado'))

        auth = self._build_auth(token, sign)
        req.append(auth)
        etree.SubElement(req, etree.QName(self.NS_FE, 'PtoVta')).text = str(pv)
        etree.SubElement(req, etree.QName(self.NS_FE, 'CbteTipo')).text = str(cbte_tipo)

        xml = etree.tostring(envelope, pretty_print=True, encoding='utf-8', xml_declaration=True)
        root = self._call_wsfe(xml, action='FECompUltimoAutorizado')

        cbte_nro_el = root.find('.//{http://ar.gov.afip.dif.FEV1/}CbteNro')
        if cbte_nro_el is None:
            raise AFIPRequestError('FECompUltimoAutorizado: no se encontró CbteNro en la respuesta')
        return int(cbte_nro_el.text)

    def solicitar_cae(
        self,
        cbte_tipo: int,
        pv: int,
        doc_tipo: int,
        doc_nro: str,
        imp_total: Decimal,
        imp_neto: Decimal,
        imp_iva: Decimal,
        fecha: str,               # 'YYYYMMDD'
        concepto: int = 1,        # 1=Productos, 2=Servicios, 3=Productos y Servicios
        iva_id: int = 5,          # 3=0% 4=10.5% 5=21% 6=27%
        imp_op_ex: Decimal = Decimal('0'),   # Importe operaciones exentas (IVA Exento)
        iva_exento: bool = False,            # True → CondicionIVAReceptorId=4, sin nodo Iva
        cbtes_asoc: list | None = None,      # Comprobantes asociados (notas de crédito)
    ) -> dict:
        """
        Solicita CAE a AFIP.

        Para notas de crédito (cbte_tipo 3/8), pasar `cbtes_asoc` con la factura
        original: [{'tipo': int, 'pv': int, 'number': int}]. AFIP exige el nodo
        <CbtesAsoc> para autorizar la NC.

        Returns:
            dict con keys: number, cae, cae_expiry (date obj)
        """
        # ── Modo mock (desarrollo/testing sin certificados) ────────────
        if self.mock:
            return _mock_cae(cbte_tipo, pv)

        token, sign = self._get_token_sign()

        # Obtener próximo número
        last = self.get_last_cbte(cbte_tipo, pv)
        number = last + 1

        envelope = etree.Element(etree.QName(self.NS_SOAPENV, 'Envelope'),
                                 nsmap={'soapenv': self.NS_SOAPENV, 'fe': self.NS_FE})
        etree.SubElement(envelope, etree.QName(self.NS_SOAPENV, 'Header'))
        body = etree.SubElement(envelope, etree.QName(self.NS_SOAPENV, 'Body'))
        req = etree.SubElement(body, etree.QName(self.NS_FE, 'FECAESolicitar'))

        auth = self._build_auth(token, sign)
        req.append(auth)

        fe_req = etree.SubElement(req, etree.QName(self.NS_FE, 'FeCAEReq'))
        header = etree.SubElement(fe_req, etree.QName(self.NS_FE, 'FeCabReq'))
        etree.SubElement(header, etree.QName(self.NS_FE, 'CantReg')).text = '1'
        etree.SubElement(header, etree.QName(self.NS_FE, 'PtoVta')).text = str(pv)
        etree.SubElement(header, etree.QName(self.NS_FE, 'CbteTipo')).text = str(cbte_tipo)

        details = etree.SubElement(fe_req, etree.QName(self.NS_FE, 'FeDetReq'))
        detail = etree.SubElement(details, etree.QName(self.NS_FE, 'FECAEDetRequest'))
        etree.SubElement(detail, etree.QName(self.NS_FE, 'Concepto')).text = str(concepto)
        etree.SubElement(detail, etree.QName(self.NS_FE, 'DocTipo')).text = str(doc_tipo)
        etree.SubElement(detail, etree.QName(self.NS_FE, 'DocNro')).text = str(doc_nro)
        etree.SubElement(detail, etree.QName(self.NS_FE, 'CbteDesde')).text = str(number)
        etree.SubElement(detail, etree.QName(self.NS_FE, 'CbteHasta')).text = str(number)
        etree.SubElement(detail, etree.QName(self.NS_FE, 'CbteFch')).text = fecha
        # Cuando es IVA Exento: ImpNeto=0, ImpOpEx=total, ImpIVA=0, sin nodo <Iva>
        xml_imp_neto  = Decimal('0') if iva_exento else imp_neto
        xml_imp_iva   = Decimal('0') if iva_exento else imp_iva
        xml_imp_op_ex = imp_op_ex   if iva_exento else Decimal('0')

        etree.SubElement(detail, etree.QName(self.NS_FE, 'ImpTotal')).text = f'{float(imp_total):.2f}'
        etree.SubElement(detail, etree.QName(self.NS_FE, 'ImpTotConc')).text = '0.00'
        etree.SubElement(detail, etree.QName(self.NS_FE, 'ImpNeto')).text = f'{float(xml_imp_neto):.2f}'
        etree.SubElement(detail, etree.QName(self.NS_FE, 'ImpOpEx')).text = f'{float(xml_imp_op_ex):.2f}'
        etree.SubElement(detail, etree.QName(self.NS_FE, 'ImpIVA')).text = f'{float(xml_imp_iva):.2f}'
        etree.SubElement(detail, etree.QName(self.NS_FE, 'ImpTrib')).text = '0.00'
        etree.SubElement(detail, etree.QName(self.NS_FE, 'MonId')).text = 'PES'
        etree.SubElement(detail, etree.QName(self.NS_FE, 'MonCotiz')).text = '1.00'
        # Detalle alícuota IVA — omitir cuando es exento (ImpNeto=0)
        if xml_imp_neto > 0:
            iva_array = etree.SubElement(detail, etree.QName(self.NS_FE, 'Iva'))
            alic = etree.SubElement(iva_array, etree.QName(self.NS_FE, 'AlicIva'))
            etree.SubElement(alic, etree.QName(self.NS_FE, 'Id')).text = str(iva_id if xml_imp_iva > 0 else 3)
            etree.SubElement(alic, etree.QName(self.NS_FE, 'BaseImp')).text = f'{float(xml_imp_neto):.2f}'
            etree.SubElement(alic, etree.QName(self.NS_FE, 'Importe')).text = f'{float(xml_imp_iva):.2f}'
        # RG 5616: Condición frente al IVA del receptor
        # Factura/NC A (cbte_tipo 1/3) → '1' (Responsable Inscripto, requiere CUIT)
        # Factura/NC B exento          → '4' (Exento)
        # Factura/NC B resto           → '5' (Consumidor Final / Monotributo)
        if cbte_tipo in (1, 3):
            cond_iva = '1'
        elif iva_exento:
            cond_iva = '4'
        else:
            cond_iva = '5'
        etree.SubElement(detail, etree.QName(self.NS_FE, 'CondicionIVAReceptorId')).text = cond_iva

        # Comprobantes asociados (obligatorio para notas de crédito)
        if cbtes_asoc:
            asoc_array = etree.SubElement(detail, etree.QName(self.NS_FE, 'CbtesAsoc'))
            for ca in cbtes_asoc:
                ca_el = etree.SubElement(asoc_array, etree.QName(self.NS_FE, 'CbteAsoc'))
                etree.SubElement(ca_el, etree.QName(self.NS_FE, 'Tipo')).text = str(ca['tipo'])
                etree.SubElement(ca_el, etree.QName(self.NS_FE, 'PtoVta')).text = str(ca['pv'])
                etree.SubElement(ca_el, etree.QName(self.NS_FE, 'Nro')).text = str(ca['number'])

        xml = etree.tostring(envelope, pretty_print=True, encoding='utf-8', xml_declaration=True)
        root = self._call_wsfe(xml, action='FECAESolicitar')

        # Parsear respuesta
        NS = 'http://ar.gov.afip.dif.FEV1/'
        logger.warning(f'WSFE FECAESolicitar response:\n{etree.tostring(root, pretty_print=True).decode()}')

        resultado = root.findtext(f'.//{{{NS}}}Resultado')
        if resultado != 'A':
            # Buscar errores reales (Err) y observaciones (Obs)
            errs = [f"[{e.findtext(f'{{{NS}}}Code')}] {e.findtext(f'{{{NS}}}Msg')}"
                    for e in root.findall(f'.//{{{NS}}}Err')]
            obs_list = [f"[{o.findtext(f'{{{NS}}}Code')}] {o.findtext(f'{{{NS}}}Msg')}"
                        for o in root.findall(f'.//{{{NS}}}Obs')]
            msg = ' | '.join(errs or obs_list) or 'Error desconocido AFIP'
            raise AFIPRequestError(f'AFIP rechazó la solicitud: {msg}')

        cae = root.findtext(f'.//{{{NS}}}CAE')
        cae_fch = root.findtext(f'.//{{{NS}}}CAEFchVto')

        if not cae:
            raise AFIPRequestError('AFIP no devolvió CAE')

        cae_expiry = datetime.date(
            int(cae_fch[:4]), int(cae_fch[4:6]), int(cae_fch[6:8])
        ) if cae_fch else None

        logger.info(f'AFIP CAE obtenido: {cae} para cbte {cbte_tipo} pv={pv} nro={number}')
        return {
            'number': number,
            'cae': cae,
            'cae_expiry': cae_expiry,
        }

    @staticmethod
    def build_afip_qr_url(
        cuit: str,
        pv: int,
        cbte_tipo: int,
        number: int,
        imp_total: Decimal,
        doc_tipo: int,
        doc_nro: str,
        cae: str,
        fecha: str,   # 'YYYY-MM-DD'
    ) -> str:
        """Genera la URL del QR de AFIP para imprimir en el comprobante."""
        data = {
            'ver': 1,
            'fecha': fecha,
            'cuit': int(cuit.replace('-', '')),
            'ptoVta': pv,
            'tipoCmp': cbte_tipo,
            'nroCmp': number,
            'importe': float(imp_total),
            'moneda': 'PES',
            'ctz': 1,
            'tipoDocRec': doc_tipo,
            'nroDocRec': int(doc_nro) if doc_nro.isdigit() else 0,
            'tipoCodAut': 'E',
            'codAut': int(cae) if cae.isdigit() else 0,
        }
        encoded = base64.b64encode(json.dumps(data, separators=(',', ':')).encode()).decode()
        return f'https://www.afip.gob.ar/fe/qr/?p={encoded}'
