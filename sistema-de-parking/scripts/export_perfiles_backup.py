"""Clasifica las patentes del backup del sistema anterior (NS) en tres perfiles
y genera un JSON  patente -> perfil  para enriquecer FrequentClient.

Las patentes viven en `credentials` (type=4, campo `n`), una por credencial, y
enlazan a `cards` via id_card. La clasificacion sale de la tarjeta y su titular.

Reglas (con precedencia):
  1. Titular de cortesia (nombre contiene EMPLEADO / FREE PASS / CORTESIA) -> AUTORIZADO
  2. Abono "Sin cargo" (id_abono=4)                                        -> PROPIETARIO
  3. Abono con tarifa (Auto/SUV/PickUp)                                    -> FRECUENTE

Entrada: archivos data-only extraidos con pg_restore --data-only -t <tabla>:
  %TEMP%\\ns_credentials.sql , %TEMP%\\ns_cards.sql , %TEMP%\\ns_cardowners.sql
Salida:  scripts\\perfiles_clientes.json
"""
import os, json, collections, re

TMP = os.environ.get('TEMP') or (os.environ.get('LOCALAPPDATA', '') + r'\Temp')
OUT = os.path.join(os.path.dirname(__file__), 'perfiles_clientes.json')
TERM = '\\.'

PROPIETARIO = 'PROPIETARIO'
FRECUENTE = 'FRECUENTE'
AUTORIZADO = 'AUTORIZADO'

ABONO_SIN_CARGO = '4'
ABONOS = {'4': 'Sin cargo', '1000007': 'Auto', '1000009': 'SUV', '1000010': 'PickUp',
          '3': 'Uso dias', '2': 'Uso horas', '1': 'Uso tickets', '1000005': 'Prepago',
          '1000015': 'Arb33000'}
CORTESIA_RE = re.compile(r'EMPLEAD|FREE\s*PASS|CORTES', re.I)


def load(name):
    with open(os.path.join(TMP, name), encoding='utf-8', errors='replace') as fh:
        lines = fh.read().splitlines()
    hdr = [l for l in lines if l.startswith('COPY ')][0]
    cols = hdr.split('(')[1].split(')')[0].split(', ')
    start = lines.index(hdr) + 1
    rows = []
    for l in lines[start:]:
        if l == TERM:
            break
        rows.append(dict(zip(cols, l.split('\t'))))
    return rows


def clean(v):
    if v is None:
        return None
    v = v.strip()
    return None if v in ('', '\\N') else v


def owner_name(o):
    return ' '.join(filter(None, (clean(o.get('name')), clean(o.get('lastname')),
                                  clean(o.get('firstname'))))) or None


def main():
    creds = load('ns_credentials.sql')
    cards = {c['id']: c for c in load('ns_cards.sql')}
    owners = {o['id']: o for o in load('ns_cardowners.sql')}

    out = {}
    counts = collections.Counter()
    skipped_no_plate = 0
    dupes = 0
    prio = {PROPIETARIO: 0, FRECUENTE: 1, AUTORIZADO: 2}

    for cr in creds:
        if cr.get('type') != '4':          # solo credenciales de patente
            continue
        plate = clean(cr.get('n'))
        if not plate:
            skipped_no_plate += 1
            continue
        plate = plate.upper().replace(' ', '')
        c = cards.get(cr['id_card'], {})
        o = owners.get(c.get('owner'), {})
        oname = owner_name(o)

        if oname and CORTESIA_RE.search(oname):
            perfil = AUTORIZADO
        elif c.get('id_abono') == ABONO_SIN_CARGO:
            perfil = PROPIETARIO
        else:
            perfil = FRECUENTE

        rec = {
            'license_plate': plate,
            'profile_type': perfil,
            'titular': oname,
            'documento': clean(o.get('document')),
            'abono': ABONOS.get(c.get('id_abono'), c.get('id_abono')),
            'freepass': c.get('freepass') == 't',
        }
        if plate in out:
            dupes += 1
            # Prioridad: PROPIETARIO > FRECUENTE > AUTORIZADO al deduplicar
            if prio[perfil] < prio[out[plate]['profile_type']]:
                counts[out[plate]['profile_type']] -= 1
                counts[perfil] += 1
                out[plate] = rec
        else:
            out[plate] = rec
            counts[perfil] += 1

    data = sorted(out.values(), key=lambda r: (r['profile_type'], r['license_plate']))
    with open(OUT, 'w', encoding='utf-8') as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)

    print('== Clasificacion de patentes (backup NS) ==')
    for k in (PROPIETARIO, FRECUENTE, AUTORIZADO):
        print('  %-12s : %d' % (k, counts[k]))
    print('  TOTAL patentes unicas : %d' % len(out))
    print('  cards sin patente (descartadas): %d' % skipped_no_plate)
    print('  patentes duplicadas en cards: %d' % dupes)
    print('  -> %s' % OUT)

    # Cobertura contra el import actual (datos_utf8.json / FrequentClient)
    root = os.path.dirname(os.path.dirname(__file__))
    fc_path = os.path.join(root, 'datos_utf8.json')
    if os.path.exists(fc_path):
        fc = json.load(open(fc_path, encoding='utf-8'))
        fc_plates = {clean(x['fields']['license_plate']).upper().replace(' ', '')
                     for x in fc if x['model'] == 'ticket.frequentclient'
                     and clean(x['fields'].get('license_plate'))}
        bk = set(out)
        print('\n== Cobertura vs FrequentClient actual (datos_utf8.json) ==')
        print('  patentes en FrequentClient : %d' % len(fc_plates))
        print('  patentes en backup NS      : %d' % len(bk))
        print('  coinciden (se clasifican)  : %d' % len(fc_plates & bk))
        print('  en FrequentClient sin match en backup : %d' % len(fc_plates - bk))
        print('  en backup sin FrequentClient          : %d' % len(bk - fc_plates))


if __name__ == '__main__':
    main()
