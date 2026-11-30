# wsfe.py - Enviar factura electrónica a AFIP (testing)

import requests
from lxml import etree
from pathlib import Path

CUIT = "20000000001"
TA_PATH = Path("afip/ta.xml")
WSFE_URL = "https://wswhomo.afip.gov.ar/wsfev1/service.asmx"


def load_ta(path: Path):
    tree = etree.parse(str(path))
    token = tree.findtext("./credentials/token")
    sign = tree.findtext("./credentials/sign")
    return token, sign


def build_invoice_request(token, sign):
    NS_SOAPENV = "http://schemas.xmlsoap.org/soap/envelope/"
    NS_FE = "http://ar.gov.afip.dif.FEV1/"

    envelope = etree.Element(etree.QName(NS_SOAPENV, "Envelope"), nsmap={"soapenv": NS_SOAPENV, "fe": NS_FE})
    etree.SubElement(envelope, etree.QName(NS_SOAPENV, "Header"))
    body = etree.SubElement(envelope, etree.QName(NS_SOAPENV, "Body"))
    request = etree.SubElement(body, etree.QName(NS_FE, "FECAESolicitar"))

    auth = etree.SubElement(request, etree.QName(NS_FE, "Auth"))
    etree.SubElement(auth, etree.QName(NS_FE, "Token")).text = token
    etree.SubElement(auth, etree.QName(NS_FE, "Sign")).text = sign
    etree.SubElement(auth, etree.QName(NS_FE, "Cuit")).text = CUIT

    fe_req = etree.SubElement(request, etree.QName(NS_FE, "FeCAEReq"))
    header = etree.SubElement(fe_req, etree.QName(NS_FE, "FeCabReq"))
    etree.SubElement(header, etree.QName(NS_FE, "CantReg")).text = "1"
    etree.SubElement(header, etree.QName(NS_FE, "PtoVta")).text = "1"
    etree.SubElement(header, etree.QName(NS_FE, "CbteTipo")).text = "11"

    details = etree.SubElement(fe_req, etree.QName(NS_FE, "FeDetReq"))
    detail = etree.SubElement(details, etree.QName(NS_FE, "FECAEDetRequest"))
    etree.SubElement(detail, etree.QName(NS_FE, "Concepto")).text = "1"
    etree.SubElement(detail, etree.QName(NS_FE, "DocTipo")).text = "99"
    etree.SubElement(detail, etree.QName(NS_FE, "DocNro")).text = "0"
    etree.SubElement(detail, etree.QName(NS_FE, "CbteDesde")).text = "1"
    etree.SubElement(detail, etree.QName(NS_FE, "CbteHasta")).text = "1"
    etree.SubElement(detail, etree.QName(NS_FE, "CbteFch")).text = "20250406"
    etree.SubElement(detail, etree.QName(NS_FE, "ImpTotal")).text = "100.00"
    etree.SubElement(detail, etree.QName(NS_FE, "ImpTotConc")).text = "0.00"
    etree.SubElement(detail, etree.QName(NS_FE, "ImpNeto")).text = "100.00"
    etree.SubElement(detail, etree.QName(NS_FE, "ImpOpEx")).text = "0.00"
    etree.SubElement(detail, etree.QName(NS_FE, "ImpIVA")).text = "0.00"
    etree.SubElement(detail, etree.QName(NS_FE, "ImpTrib")).text = "0.00"
    etree.SubElement(detail, etree.QName(NS_FE, "MonId")).text = "PES"
    etree.SubElement(detail, etree.QName(NS_FE, "MonCotiz")).text = "1.00"

    return etree.tostring(envelope, pretty_print=True, encoding="utf-8", xml_declaration=True)


def send_invoice(xml: bytes):
    headers = {"Content-Type": "text/xml; charset=utf-8"}
    response = requests.post(WSFE_URL, data=xml, headers=headers)
    print("Status:", response.status_code)
    print(response.text)


if __name__ == "__main__":
    token, sign = load_ta(TA_PATH)
    xml = build_invoice_request(token, sign)
    send_invoice(xml)
