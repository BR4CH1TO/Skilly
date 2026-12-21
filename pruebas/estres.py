"""Pruebas de carga y estrés HTTP contra Skilly.

Uso: con el servidor en marcha (recomendado gunicorn -c backend/gunicorn.conf.py):
    python pruebas/estres.py resultados_estres.json
Variables opcionales: SKILLY_HOST, SKILLY_PORT (por defecto 8000) y SOLO_RAFAGA=1 para repetir
solo la ráfaga de inicio de sesión (vacía antes la colección intentos).
"""
import json, sys, time, statistics, threading, http.client, uuid
from concurrent.futures import ThreadPoolExecutor

import os
HOST = os.getenv("SKILLY_HOST", "127.0.0.1")
PORT = int(os.getenv("SKILLY_PORT", "8000"))


def get(path):
    c = http.client.HTTPConnection(HOST, PORT, timeout=30)
    t = time.perf_counter()
    try:
        c.request("GET", path)
        r = c.getresponse(); r.read(); code = r.status
    except Exception:
        code = 0
    finally:
        c.close()
    return code, (time.perf_counter() - t) * 1000


def pct(v, p):
    v = sorted(v); k = max(0, min(len(v) - 1, int(round(p / 100 * len(v) + 0.5)) - 1))
    return v[k]


def scenario(name, path, conc, total):
    t0 = time.perf_counter()
    with ThreadPoolExecutor(conc) as ex:
        res = list(ex.map(lambda _: get(path), range(total)))
    dur = time.perf_counter() - t0
    lat = [ms for c, ms in res]
    errors = sum(1 for c, _ in res if c != 200)
    out = dict(escenario=name, ruta=path, concurrencia=conc, peticiones=total, errores=errors,
               tasa_error=round(errors / total * 100, 2), rps=round(total / dur, 1),
               p50=round(pct(lat, 50), 1), p95=round(pct(lat, 95), 1), p99=round(pct(lat, 99), 1),
               max=round(max(lat), 1), media=round(statistics.mean(lat), 1))
    print(out)
    return out


import os
results = json.load(open(sys.argv[1] if len(sys.argv) > 1 else "resultados_estres.json")) if os.getenv("SOLO_RAFAGA") else {"carga": [], "fuerza_bruta": None}
for conc, total in (() if os.getenv("SOLO_RAFAGA") else ((1, 200), (10, 500), (50, 1000), (100, 2000), (200, 2000))):
    results["carga"].append(scenario("Catálogo público", "/api/catalogo/", conc, total))
if not os.getenv("SOLO_RAFAGA"): results["carga"].append(scenario("Vitrina HTML", "/", 50, 1000))
if not os.getenv("SOLO_RAFAGA"): results["carga"].append(scenario("Ficha de servicio", "/api/catalogo/servicios/servicio-marketing/", 50, 1000))

# Fuerza bruta concurrente sobre el límite de intentos (10 por IP+correo en 15 min)
c = http.client.HTTPConnection(HOST, PORT); c.request("GET", "/api/auth/sesion/"); r = c.getresponse()
token = json.loads(r.read())["csrfToken"]; cookie = r.getheader("Set-Cookie").split(";")[0]; c.close()
email = f"rafaga-{uuid.uuid4().hex[:6]}@example.com"
barrier = threading.Barrier(40)


def attempt(_):
    c = http.client.HTTPConnection(HOST, PORT, timeout=30)
    body = json.dumps({"correo": email, "password": "Incorrecta-123"})
    barrier.wait()
    c.request("POST", "/api/auth/login/", body, {"Content-Type": "application/json", "X-CSRFToken": token, "Cookie": cookie})
    s = c.getresponse().status; c.close(); return s


with ThreadPoolExecutor(40) as ex:
    codes = list(ex.map(attempt, range(40)))
results["fuerza_bruta"] = {"intentos_simultaneos": 40, "rechazados_401": codes.count(401), "bloqueados_429": codes.count(429),
                           "otros": len(codes) - codes.count(401) - codes.count(429), "limite_teorico": 10}
print(results["fuerza_bruta"])
json.dump(results, open(sys.argv[1] if len(sys.argv) > 1 else "resultados_estres.json", "w"), ensure_ascii=False, indent=1)
