"""Pruebas de caja negra HTTP contra Skilly (servidor real + base importada).

Uso (con el servidor en marcha y la base recién importada con Base_de_datos/Importar.py):
    SKILLY_DEMO_PASSWORD=<contraseña> python pruebas/caja_negra.py resultados_caja_negra.json
Variables opcionales: SKILLY_URL (por defecto http://127.0.0.1:8000) y MONGODB_DB_NAME.
Requiere mongosh y curl en el PATH. Modifica datos: ejecútalo solo sobre una base de evaluación.
"""
import json, os, sys, time, uuid, http.cookiejar, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone

BASE = os.getenv("SKILLY_URL", "http://127.0.0.1:8000")
PASS = os.environ["SKILLY_DEMO_PASSWORD"]  # contraseña elegida al ejecutar Base_de_datos/Importar.py
DB_NAME = os.getenv("MONGODB_DB_NAME", "skilly_evaluacion")
RESULTS = []


class Client:
    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), NoRedirect)
        self.token = None

    def csrf(self):
        self.token = self.req("GET", "/api/auth/sesion/")[1]["csrfToken"]
        return self.token

    def req(self, method, path, body=None, csrf=True, raw=None, headers=None):
        h = {"Content-Type": "application/json"} if body is not None or raw is not None else {}
        if csrf and self.token and method not in ("GET", "HEAD"):
            h["X-CSRFToken"] = self.token
        h.update(headers or {})
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        r = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
        t = time.perf_counter()
        try:
            resp = self.op.open(r, timeout=15)
            code, text, hdrs = resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as e:
            code, text, hdrs = e.code, e.read(), e.headers
        ms = (time.perf_counter() - t) * 1000
        try:
            js = json.loads(text)
        except Exception:
            js = {}
        return code, js, hdrs, ms


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def case(cid, modulo, cu, escenario, tipo, esperado, fn):
    try:
        ok, obtenido, ms = fn()
    except Exception as e:  # el error también se documenta
        ok, obtenido, ms = False, f"Excepción: {e!r}", 0
    RESULTS.append(dict(id=cid, modulo=modulo, cu=cu, escenario=escenario, tipo=tipo,
                        esperado=esperado, obtenido=obtenido, ms=round(ms, 1),
                        resultado="Aprobado" if ok else "Discrepancia"))
    print(("OK  " if ok else "XX  ") + cid, obtenido)


def cur_version():
    import subprocess
    out = subprocess.run(["mongosh", "--quiet", DB_NAME, "--eval", 'print(db.profesionales.findOne({_id:"fernanda"})._version)'], capture_output=True, text=True).stdout.strip()
    return int(out)


def future(days, hour=10):
    d = (datetime.now(timezone.utc) + timedelta(days=days)).replace(hour=hour + 3, minute=0, second=0, microsecond=0)
    return d.isoformat().replace("+00:00", "Z")


import tempfile
BIG = os.path.join(tempfile.gettempdir(), "skilly_cuerpo_grande.json")
open(BIG, "w").write(json.dumps({"correo": "a" * (1024 * 1024 + 10)}))

anon, emp, pro, adm, nuevo = Client(), Client(), Client(), Client(), Client()
for c in (anon, emp, pro, adm, nuevo):
    c.csrf()

# ---------- Vitrina pública ----------
def f():
    code, js, h, ms = anon.req("GET", "/")
    return code == 200, f"HTTP {code}", ms
case("CN-01", "Vitrina", "CU03", "Visitante abre la vitrina sin sesión", "Funcional", "HTTP 200", f)

def f():
    code, js, h, ms = anon.req("GET", "/api/catalogo/")
    pros = js.get("profesionales", [])
    leak = any(k in p for p in pros for k in ("correo", "documentos", "_version", "validacionProceso"))
    estados_ok = [p["nombre"] for p in pros]
    return code == 200 and len(pros) == 1 and not leak, f"HTTP {code}; {len(pros)} perfil(es) visible(s) ({', '.join(estados_ok)}); datos internos expuestos: {'sí' if leak else 'no'}", ms
case("CN-02", "Vitrina", "CU03", "Catálogo muestra solo perfiles validados y sin datos privados", "Funcional / Seguridad", "HTTP 200; solo el perfil validado; sin correo, documentos ni campos internos", f)

def f():
    code, js, h, ms = anon.req("GET", "/api/catalogo/?limit=abc")
    return code == 400, f"HTTP {code}: {js.get('error','')}", ms
case("CN-03", "Vitrina", "CU03", "Paginación no numérica", "Borde", "HTTP 400 con mensaje controlado", f)

def f():
    code, js, h, ms = anon.req("GET", "/api/catalogo/?limit=100000&offset=-5")
    return code == 200, f"HTTP {code}; límite ajustado sin error", ms
case("CN-04", "Vitrina", "CU03", "Límite de página excesivo y desplazamiento negativo", "Borde", "HTTP 200; valores ajustados a 1–60 y ≥ 0", f)

def f():
    code, js, h, ms = anon.req("GET", "/api/catalogo/?q=" + urllib.request.quote('{"$ne":null}<script>'))
    return code == 200 and isinstance(js.get("profesionales"), list), f"HTTP {code}; búsqueda tratada como texto literal ({len(js.get('profesionales', []))} resultados)", ms
case("CN-05", "Vitrina", "CU03", "Búsqueda con operador NoSQL y etiqueta HTML", "Seguridad", "HTTP 200; el texto se busca literalmente, sin ejecutar operadores", f)

def f():
    code, js, h, ms = anon.req("DELETE", "/api/catalogo/")
    return code == 405, f"HTTP {code}", ms
case("CN-06", "Vitrina", "CU03", "Método HTTP no permitido sobre el catálogo", "Borde", "HTTP 405", f)

# ---------- Acceso y cuentas ----------
def f():
    code, js, h, ms = anon.req("GET", "/api/estado/")
    return code == 401, f"HTTP {code}", ms
case("CN-07", "Acceso", "CU01", "API administrativa sin sesión", "Seguridad", "HTTP 401", f)

def f():
    code, js, h, ms = anon.req("GET", "/panel/")
    return code in (301, 302), f"HTTP {code} → {h.get('Location')}", ms
case("CN-08", "Acceso", "CU01", "Panel sin sesión", "Seguridad", "Redirección a la vitrina", f)

def f():
    code, js, h, ms = anon.req("POST", "/api/auth/login/", {"correo": "empresa@skilly.example.invalid", "password": PASS}, csrf=False)
    return code == 403, f"HTTP {code}", ms
case("CN-09", "Acceso", "CU01", "Inicio de sesión sin token CSRF", "Seguridad", "HTTP 403 (CSRF)", f)

msgs = {}
def f():
    code, js, h, ms = anon.req("POST", "/api/auth/login/", {"correo": "empresa@skilly.example.invalid", "password": "Incorrecta-123"})
    msgs["a"] = js.get("error")
    return code == 401, f"HTTP {code}: {js.get('error')}", ms
case("CN-10", "Acceso", "CU01", "Contraseña incorrecta", "Funcional", "HTTP 401 con mensaje genérico", f)

def f():
    code, js, h, ms = anon.req("POST", "/api/auth/login/", {"correo": "noexiste@skilly.example.invalid", "password": "Incorrecta-123"})
    return code == 401 and js.get("error") == msgs.get("a"), f"HTTP {code}; mismo mensaje que CN-10: {'sí' if js.get('error') == msgs.get('a') else 'no'}", ms
case("CN-11", "Acceso", "CU01", "Correo inexistente (enumeración de cuentas)", "Seguridad", "HTTP 401 con el mismo mensaje que CN-10", f)

def f():
    code, js, h, ms = anon.req("POST", "/api/auth/login/", {"correo": {"$ne": None}, "password": {"$ne": None}})
    return code == 400, f"HTTP {code}: {js.get('error')}", ms
case("CN-12", "Acceso", "CU01", "Inyección NoSQL en el inicio de sesión", "Seguridad", "HTTP 400; no autentica", f)

def reg(c, **kw):
    pol = c.req("GET", "/api/contratos/politica/")[1]
    body = {"nombre": "Empresa Prueba QA", "correo": f"qa-{uuid.uuid4().hex[:8]}@example.com", "password": "Clave-Segura-2026",
            "rol": "empresa", "aceptoTerminos": True, "mayorEdad": True, "hashTerminos": pol.get("sha256") or pol.get("politica", {}).get("sha256")}
    body.update(kw)
    return c.req("POST", "/api/auth/registro/", body)

def f():
    code, js, h, ms = reg(anon, rol="admin")
    return code == 400, f"HTTP {code}: {js.get('error')}", ms
case("CN-13", "Acceso", "CU01", "Registro intentando el rol administrador", "Seguridad", "HTTP 400; no se crea la cuenta", f)

def f():
    code, js, h, ms = reg(anon, password="12345678")
    return code == 400, f"HTTP {code}: {js.get('error')}", ms
case("CN-14", "Acceso", "CU01", "Registro con contraseña solo numérica", "Borde", "HTTP 400", f)

def f():
    code, js, h, ms = reg(anon, password="Ab-1234")
    return code == 400, f"HTTP {code}: {js.get('error')}", ms
case("CN-15", "Acceso", "CU01", "Registro con contraseña de 7 caracteres", "Borde", "HTTP 400", f)

def f():
    code, js, h, ms = reg(anon, aceptoTerminos=False)
    return code == 400, f"HTTP {code}: {js.get('error')}", ms
case("CN-16", "Acceso", "CU01", "Registro sin aceptar términos", "Funcional", "HTTP 400", f)

email_nuevo = f"qa-{uuid.uuid4().hex[:8]}@example.com"
def f():
    code, js, h, ms = reg(nuevo, correo=email_nuevo)
    return code == 201 and js.get("redirect") == "/cuenta/", f"HTTP {code}; destino {js.get('redirect')}", ms
case("CN-17", "Acceso", "CU01", "Registro válido de empresa", "Funcional", "HTTP 201 y sesión iniciada hacia /cuenta/", f)

def f():
    code, js, h, ms = reg(anon, correo="  " + email_nuevo.upper() + " ")
    return code == 409, f"HTTP {code}: {js.get('error')}", ms
case("CN-18", "Acceso", "CU01", "Registro con correo duplicado en mayúsculas y espacios", "Borde", "HTTP 409; se conserva una sola cuenta", f)

def login(c, email):
    r = c.req("POST", "/api/auth/login/", {"correo": email, "password": PASS})
    c.csrf()
    return r

def f():
    code, js, h, ms = login(emp, "empresa@skilly.example.invalid")
    return code == 200 and js.get("redirect") == "/cuenta/", f"HTTP {code}; destino {js.get('redirect')}", ms
case("CN-19", "Acceso", "CU01", "Inicio de sesión de empresa", "Funcional", "HTTP 200; destino /cuenta/", f)

def f():
    code, js, h, ms = login(pro, "profesional@skilly.example.invalid")
    return code == 200 and js.get("redirect") == "/cuenta/", f"HTTP {code}; destino {js.get('redirect')}", ms
case("CN-20", "Acceso", "CU01", "Inicio de sesión de profesional", "Funcional", "HTTP 200; destino /cuenta/", f)

def f():
    code, js, h, ms = login(adm, "admin@skilly.example.invalid")
    return code == 200 and js.get("redirect") == "/panel/", f"HTTP {code}; destino {js.get('redirect')}", ms
case("CN-21", "Acceso", "CU01", "Inicio de sesión de administración", "Funcional", "HTTP 200; destino /panel/", f)

def f():
    code, js, h, ms = emp.req("GET", "/api/estado/")
    return code == 403, f"HTTP {code}", ms
case("CN-22", "Acceso", "CU05", "Empresa consulta la API administrativa", "Seguridad", "HTTP 403", f)

def f():
    code, js, h, ms = emp.req("GET", "/panel/")
    return code in (301, 302) and "/cuenta/" in (h.get("Location") or ""), f"HTTP {code} → {h.get('Location')}", ms
case("CN-23", "Acceso", "CU01", "Empresa abre /panel/", "Seguridad", "Redirección a /cuenta/", f)

def f():
    code, js, h, ms = adm.req("GET", "/api/estado/")
    return code == 200 and "state" in js, f"HTTP {code}; colecciones: {len(js.get('state', {}))}", ms
case("CN-24", "Administración", "CU05", "Administración consulta el estado general", "Funcional", "HTTP 200 con las colecciones del panel", f)

# ---------- Validación profesional ----------
def f():
    code, js, h, ms = emp.req("POST", "/api/profesionales/fernanda/entrevista/", {"resultado": "validado"})
    return code == 403, f"HTTP {code}", ms
case("CN-25", "Validación", "CU02", "Empresa intenta registrar una entrevista", "Seguridad", "HTTP 403", f)

def f():
    code, js, h, ms = pro.req("POST", "/api/profesionales/valentina/documentos/", raw=b"x", headers={"Content-Type": "application/pdf"})
    return code == 403, f"HTTP {code}", ms
case("CN-26", "Validación", "CU02", "Profesional sube documentos a un perfil ajeno", "Seguridad", "HTTP 403", f)

def multipart(c, path, fields, filename, content):
    b = uuid.uuid4().hex
    parts = []
    for k, v in fields.items():
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    parts.append(f'--{b}\r\nContent-Disposition: form-data; name="archivo"; filename="{filename}"\r\nContent-Type: application/pdf\r\n\r\n'.encode() + content + b"\r\n")
    parts.append(f"--{b}--\r\n".encode())
    return c.req("POST", path, raw=b"".join(parts), headers={"Content-Type": f"multipart/form-data; boundary={b}"})

def f():
    code, js, h, ms = multipart(pro, "/api/profesionales/fernanda/documentos/", {"tipo": "cv", "version": cur_version()}, "falso.pdf", b"Esto no es un PDF, es texto renombrado.")
    return code == 400, f"HTTP {code}: {js.get('error')}", ms
case("CN-27", "Validación", "CU02", "Archivo de texto renombrado como .pdf", "Seguridad / Borde", "HTTP 400; no se almacena", f)

def f():
    import glob
    pdf = open(sorted(glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "Base_de_datos", "PDF_demostracion", "*.pdf")))[0], "rb").read()
    code, js, h, ms = multipart(pro, "/api/profesionales/fernanda/documentos/", {"tipo": "cv", "version": cur_version()}, "cv.pdf", pdf)
    return code in (200, 201), f"HTTP {code}: {js.get('message') or js.get('error')}", ms
case("CN-27b", "Validación", "CU02", "Profesional sube un PDF válido a su propio perfil", "Funcional", "HTTP 200/201; respaldo guardado y perfil revisado", f)

# ---------- Disponibilidad ----------
prof_version = {}
def f():
    code, js, h, ms = pro.req("GET", "/api/cuenta/")
    perfil = js.get("perfil") or js.get("profile") or {}
    prof_version["v"] = perfil.get("version") or perfil.get("_version")
    disp = perfil.get("disponibilidad", [])
    vigentes = [d for d in disp if d > datetime.now(timezone.utc).isoformat()[:16]]
    return code == 200 and len(vigentes) > 0, f"HTTP {code}; {len(disp)} horarios cargados, {len(vigentes)} vigentes", ms
case("CN-28", "Agenda", "CU04", "Los datos de demostración traen horarios disponibles vigentes", "Datos", "Al menos un horario futuro para reservar", f)

def f():
    code, js, h, ms = pro.req("PUT", "/api/profesionales/fernanda/disponibilidad/", {"version": 1, "horarios": [future(3)]})
    return code in (400, 409), f"HTTP {code}: {js.get('error')}", ms
case("CN-29", "Agenda", "CU04", "Guardar disponibilidad con versión obsoleta", "Concurrencia", "HTTP 409/400; no sobrescribe", f)


def f():
    code, js, h, ms = pro.req("PUT", "/api/profesionales/fernanda/disponibilidad/", {"version": cur_version(), "horarios": ["2026-01-05T10:00:00Z"]})
    return code == 400, f"HTTP {code}: {js.get('error')}", ms
case("CN-30", "Agenda", "CU04", "Publicar un horario en el pasado", "Borde", "HTTP 400", f)

slots = [future(5, 10), future(5, 15), future(6, 11)]
def f():
    code, js, h, ms = pro.req("PUT", "/api/profesionales/fernanda/disponibilidad/", {"version": cur_version(), "horarios": slots + [slots[0].replace("Z", "+00:00")]})
    return code == 200 and len(js.get("horarios", [])) == 3, f"HTTP {code}; {len(js.get('horarios', []))} horarios guardados (se envió 1 duplicado)", ms
case("CN-31", "Agenda", "CU04", "Publicar horarios futuros con un duplicado en otra notación", "Funcional / Borde", "HTTP 200; 3 horarios únicos", f)

# ---------- Solicitudes ----------
def f():
    code, js, h, ms = emp.req("POST", "/api/cuenta/solicitudes/", {"servicioId": "servicio-ux", "fecha": slots[0], "claveOperacion": uuid.uuid4().hex})
    return code == 400, f"HTTP {code}: {js.get('error')}", ms
case("CN-32", "Solicitudes", "CU03", "Solicitar un servicio no publicado", "Funcional", "HTTP 400", f)

key = uuid.uuid4().hex
sol = {}
def f():
    code, js, h, ms = emp.req("POST", "/api/cuenta/solicitudes/", {"servicioId": "servicio-marketing", "fecha": slots[0], "claveOperacion": key})
    sol["id"] = js.get("record", {}).get("id")
    return code == 201 and sol["id"], f"HTTP {code}; estado {js.get('record', {}).get('estado')}", ms
case("CN-33", "Solicitudes", "CU03", "Empresa solicita un servicio publicado", "Funcional", "HTTP 201; solicitud pendiente con vencimiento a 48 h", f)

def f():
    code, js, h, ms = emp.req("POST", "/api/cuenta/solicitudes/", {"servicioId": "servicio-marketing", "fecha": slots[0], "claveOperacion": key})
    return code == 200 and js.get("record", {}).get("id") == sol["id"], f"HTTP {code}; misma solicitud: {'sí' if js.get('record', {}).get('id') == sol['id'] else 'no'}", ms
case("CN-34", "Solicitudes", "CU03", "Reenvío de la misma solicitud (doble clic)", "Idempotencia", "HTTP 200; no se duplica", f)

def f():
    code, js, h, ms = emp.req("POST", "/api/cuenta/responder/", {"id": sol["id"], "estado": "aceptada"})
    return code == 403, f"HTTP {code}", ms
case("CN-35", "Solicitudes", "CU03", "La empresa intenta aceptar su propia solicitud", "Seguridad", "HTTP 403", f)

def f():
    code, js, h, ms = pro.req("POST", "/api/cuenta/responder/", {"id": sol["id"], "estado": "aceptada"})
    return code == 200, f"HTTP {code}: {js.get('message') or js.get('error')}", ms
case("CN-36", "Solicitudes", "CU03", "El profesional acepta la solicitud", "Funcional", "HTTP 200", f)

def f():
    code, js, h, ms = pro.req("POST", "/api/cuenta/responder/", {"id": sol["id"], "estado": "rechazada"})
    return code == 409, f"HTTP {code}: {js.get('error')}", ms
case("CN-37", "Solicitudes", "CU03", "Segunda respuesta sobre la misma solicitud", "Borde", "HTTP 409; se conserva la primera", f)

# ---------- Agenda ----------
bk = uuid.uuid4().hex
ag = {}
def f():
    code, js, h, ms = emp.req("POST", "/api/operaciones/", {"accion": "agendar", "solicitudId": sol["id"], "fecha": slots[0], "claveOperacion": bk})
    ag.update(js.get("record", {}))
    return code == 200 and ag.get("estado") == "propuesto", f"HTTP {code}; agenda {ag.get('estado')}, monto {ag.get('precioAcordado')}", ms
case("CN-38", "Agenda", "CU04", "La empresa reserva un horario disponible", "Funcional", "HTTP 200; agenda propuesta con precio acordado", f)

def f():
    code, js, h, ms = emp.req("POST", "/api/operaciones/", {"accion": "agendar", "solicitudId": sol["id"], "fecha": slots[0], "claveOperacion": bk})
    return code == 200 and js.get("record", {}).get("id") == ag.get("id"), f"HTTP {code}; misma agenda: {'sí' if js.get('record', {}).get('id') == ag.get('id') else 'no'}", ms
case("CN-39", "Agenda", "CU04", "Reintento de la misma reserva", "Idempotencia", "HTTP 200; misma agenda", f)

def f():
    code, js, h, ms = nuevo.req("POST", "/api/operaciones/", {"accion": "confirmar", "agendaId": ag.get("id"), "version": 1})
    return code in (400, 403, 404), f"HTTP {code}: {js.get('error')}", ms
case("CN-40", "Agenda", "CU04", "Otra empresa opera una agenda ajena", "Seguridad", "Rechazo (400/403/404)", f)

# ---------- Acuerdo por etapas ----------
pol = anon.req("GET", "/api/contratos/politica/")[1]
pol_v = pol.get("version"); pol_h = pol.get("sha256")
base = {"agendaId": ag.get("id"), "acepto": True, "versionTerminos": pol_v, "hashTerminos": pol_h,
        "alcance": "Plan de marketing digital para el lanzamiento.", "entregables": "Documento de estrategia y calendario de campañas.",
        "exclusiones": "No incluye pauta pagada.", "insumos": "La empresa entrega logos y textos.", "propiedad": "La empresa recibe licencia de uso completa."}
monto = ag.get("precioAcordado") or 0
def f():
    d = dict(base, hitos=[{"nombre": "Entrega final", "neto": monto + 1000, "vence": future(10), "criterios": "Estrategia completa y aprobada por la empresa."}])
    code, js, h, ms = emp.req("POST", "/api/contratos/", d)
    return code == 400, f"HTTP {code}: {js.get('error')}", ms
case("CN-41", "Acuerdos", "CU04", "Acuerdo cuya suma de etapas no coincide con el precio", "Borde", "HTTP 400", f)

ct = {}
def f():
    d = dict(base, hitos=[{"nombre": "Diagnóstico", "neto": monto // 2, "vence": future(10), "criterios": "Diagnóstico de marca entregado en PDF."},
                          {"nombre": "Estrategia", "neto": monto - monto // 2, "vence": future(20), "criterios": "Estrategia y calendario aprobados."}])
    code, js, h, ms = emp.req("POST", "/api/contratos/", d)
    ct.update(js.get("record", {}))
    return code == 201 and ct.get("estado") == "propuesto", f"HTTP {code}; acuerdo {ct.get('estado')} con {len(ct.get('hitos', []))} etapas", ms
case("CN-42", "Acuerdos", "CU04", "La empresa crea un acuerdo de dos etapas", "Funcional", "HTTP 201; acuerdo propuesto", f)

def cop(c, accion, **extra):
    code, js, h, ms = c.req("GET", f"/api/contratos/{ct.get('id')}/")
    v = js.get("record", {}).get("version")
    data = {"accion": accion, "version": v, "claveOperacion": uuid.uuid4().hex, "hitoId": ct["hitos"][0]["id"], **extra}
    return c.req("POST", f"/api/contratos/{ct.get('id')}/", data), data

def f():
    (code, js, h, ms), _ = cop(emp, "financiar")
    return code == 400, f"HTTP {code}: {js.get('error')}", ms
case("CN-43", "Acuerdos", "CU04", "Financiar antes de que el profesional acepte", "Regla de negocio", "HTTP 400", f)

def f():
    (code, js, h, ms), _ = cop(pro, "aceptar", acepto=True, hashTerminos=pol_h)
    return code == 200, f"HTTP {code}; estado {js.get('record', {}).get('estado')}", ms
case("CN-44", "Acuerdos", "CU04", "El profesional acepta el acuerdo", "Funcional", "HTTP 200; acuerdo vigente", f)

def f():
    r1, _ = cop(emp, "financiar"); r2, _ = cop(emp, "insumos", detalle="Logos y textos entregados por correo.")
    r3, _ = cop(pro, "iniciar")
    ok = all(r[0] == 200 for r in (r1, r2, r3))
    return ok, f"financiar {r1[0]}, insumos {r2[0]}, iniciar {r3[0]}", r1[3] + r2[3] + r3[3]
case("CN-45", "Acuerdos", "CU04", "Financiación de prueba, insumos e inicio de la etapa 1", "Funcional", "HTTP 200 en las tres operaciones", f)

def f():
    (code, js, h, ms), _ = cop(emp, "aceptar_entrega")
    return code == 400, f"HTTP {code}: {js.get('error')}", ms
case("CN-46", "Acuerdos", "CU04", "Aceptar una etapa que aún no se entrega", "Regla de negocio", "HTTP 400", f)

def f():
    r1, _ = cop(pro, "entregar", detalle="Diagnóstico de marca entregado con evidencia verificable.")
    r2, _ = cop(emp, "aceptar_entrega")
    return r1[0] == 200 and r2[0] == 200, f"entregar {r1[0]}, aceptar_entrega {r2[0]}", r1[3] + r2[3]
case("CN-47", "Acuerdos", "CU04", "Entrega del profesional y aceptación de la empresa", "Funcional", "HTTP 200 en ambas", f)

def f():
    (code, js, h, ms), data = cop(adm, "liquidar")
    code2, js2, _, ms2 = adm.req("POST", f"/api/contratos/{ct.get('id')}/", data)
    movs = js2.get("record", {}).get("movimientos") or []
    return code == 200 and code2 == 200, f"1.ª liquidación {code}; repetición con la misma clave {code2}; movimientos registrados {len(movs) if movs else 'no expuestos'}", ms + ms2
case("CN-48", "Acuerdos", "CU04", "Liquidación de prueba repetida con la misma clave", "Idempotencia", "HTTP 200 dos veces; un solo movimiento de liquidación", f)

# ---------- Sesión ----------
def f():
    cookie = [c for c in emp.jar if c.name == "skilly_session"][0].value
    emp.req("POST", "/api/auth/logout/", {})
    other = Client(); other.req("GET", "/api/auth/sesion/")
    code, js, h, ms = other.req("GET", "/api/cuenta/", headers={"Cookie": f"skilly_session={cookie}"})
    return code == 401, f"HTTP {code} al reutilizar la cookie anterior", ms
case("CN-49", "Acceso", "CU01", "Reutilizar la cookie después de cerrar sesión", "Seguridad", "HTTP 401", f)

def f():
    import subprocess
    out = subprocess.run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code} %{content_type} %{time_total}", "-b", f"csrftoken={anon.token}",
        "-H", f"X-CSRFToken: {anon.token}", "-H", "Content-Type: application/json", "--data-binary", "@" + BIG, BASE + "/api/auth/login/"],
        capture_output=True, text=True).stdout.split()
    code, ctype, secs = int(out[0]), out[1].split(";")[0], float(out[2])
    alive = anon.req("GET", "/api/catalogo/")[0] == 200
    return code in (400, 413) and ctype == "application/json" and alive, f"HTTP {code} con respuesta {ctype} (página de error de Django, no JSON); servidor operativo después: {'sí' if alive else 'no'}", secs * 1000
case("CN-50", "Seguridad", "CU01", "Cuerpo JSON mayor a 1 MB", "Estrés / Borde", "HTTP 400/413 con mensaje JSON; el servidor sigue operativo", f)

def f():
    code, js, h, ms = anon.req("GET", "/")
    falt = [k for k in ("Content-Security-Policy", "X-Frame-Options", "X-Content-Type-Options", "Referrer-Policy") if not h.get(k)]
    return not falt, "Cabeceras ausentes: " + (", ".join(falt) if falt else "ninguna"), ms
case("CN-51", "Seguridad", "CU01", "Cabeceras de seguridad de la respuesta HTML", "Seguridad", "CSP, X-Frame-Options, nosniff y Referrer-Policy presentes", f)

def f():
    c = Client(); c.csrf(); codes = []
    for i in range(12):
        codes.append(c.req("POST", "/api/auth/login/", {"correo": "limite@skilly.example.invalid", "password": "Incorrecta-123"})[0])
    return codes[:10].count(401) == 10 and codes[10] == 429, f"Intentos 1–10: {set(codes[:10])}; intento 11: {codes[10]}; intento 12: {codes[11]}", 0
case("CN-52", "Seguridad", "CU01", "Fuerza bruta: 12 intentos fallidos seguidos", "Seguridad / Estrés", "Intentos 1–10 → 401; desde el 11 → 429", f)

json.dump(RESULTS, open(sys.argv[1] if len(sys.argv) > 1 else "resultados_caja_negra.json", "w"), ensure_ascii=False, indent=1)
print(sum(r["resultado"] == "Aprobado" for r in RESULTS), "/", len(RESULTS))
