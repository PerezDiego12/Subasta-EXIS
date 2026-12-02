"""Servidor web de subastas. Solo usa la librería estándar de Python.

- Sirve la página (carpeta static/).
- Tiempo real: Server-Sent Events (/api/eventos). Acciones: POST /api/accion.
- Catálogo: API pública RAWG Video Games Database (con respaldo local si no hay clave o internet).
- Base de datos SQLite (subastas.db): cuentas de usuario e inventario vendido.
- Acceso como comprador, vendedor o visitante; cuentas con contraseña o con Google.
"""
import hashlib, hmac, itertools, json, os, queue, random, re, secrets, sqlite3, threading, time
import unicodedata
from contextlib import closing
import urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOST, PORT = "0.0.0.0", 8000
BASE = Path(__file__).parent
STATIC = BASE / "static"
ARCHIVO_INV = BASE / "inventario_vendido.json"     # formato antiguo: se migra a la base de datos
DB_PATH = BASE / "subastas.db"
RAWG_URL = "https://api.rawg.io/api"
TTL_CACHE = 600      # s que se reutiliza una búsqueda ya hecha (cuida la cuota de la API)
RETENCION = 600      # s que una sala terminada sigue visible si queda vacía
GRACIA = 8           # s que se espera a que un usuario desconectado vuelva (recargar la página)

lock = threading.RLock()          # protege usuarios, salas, inventario y catálogo
usuarios = {}                     # token -> usuario
salas = {}                        # id -> sala
inventario = []                   # ventas realizadas (se guarda en disco)
contador = itertools.count(1)

GENEROS_ES = {"Action": "Acción", "Indie": "Indie", "Adventure": "Aventura", "RPG": "RPG",
              "Strategy": "Estrategia", "Shooter": "Disparos", "Casual": "Casual",
              "Simulation": "Simulación", "Puzzle": "Puzzle", "Arcade": "Arcade",
              "Platformer": "Plataformas", "Racing": "Carreras", "Sports": "Deportes",
              "Fighting": "Lucha", "Massively Multiplayer": "Multijugador masivo",
              "Family": "Familiar", "Board Games": "Juegos de mesa", "Educational": "Educativo",
              "Card": "Cartas"}


def leer_clave():
    """La clave de RAWG nunca sale del servidor: variable RAWG_API_KEY o archivo rawg_key.txt."""
    clave = os.environ.get("RAWG_API_KEY", "").strip()
    if not clave:
        try:
            clave = (BASE / "rawg_key.txt").read_text("utf-8").strip()
        except OSError:
            clave = ""
    return clave


RAWG_KEY = leer_clave()

# Catálogo de ejemplo para cuando no hay clave o no hay conexión: (nombre, año, géneros, slugs, descripción)
RESPALDO = [
    ("The Witcher 3: Wild Hunt", "2015", ["RPG", "Acción"], ["role-playing-games-rpg", "action"],
     "Rol de mundo abierto: caza monstruos y decide el destino de un continente."),
    ("Portal 2", "2011", ["Puzzle", "Aventura"], ["puzzle", "adventure"],
     "Puzzles con portales, un humor inolvidable y modo cooperativo."),
    ("Hollow Knight", "2017", ["Plataformas", "Indie"], ["platformer", "indie"],
     "Aventura de exploración dibujada a mano en un reino de insectos."),
    ("Celeste", "2018", ["Plataformas", "Indie"], ["platformer", "indie"],
     "Escalada precisa y exigente con una historia muy humana."),
    ("Stardew Valley", "2016", ["Simulación", "Indie"], ["simulation", "indie"],
     "Hereda una granja, cultiva, pesca y hazte amigo del pueblo."),
    ("Doom Eternal", "2020", ["Disparos", "Acción"], ["shooter", "action"],
     "Combate frenético contra legiones del infierno."),
    ("Hades", "2020", ["Acción", "Indie"], ["action", "indie"],
     "Roguelike de acción: escapa del inframundo una y otra vez."),
    ("Forza Horizon 5", "2021", ["Carreras"], ["racing"],
     "Carreras de mundo abierto por los paisajes de México."),
]
indice = {}                       # id -> juego (todo lo que se ha mostrado alguna vez)
cache_busquedas = {}              # (q, género, página) -> (hora, resultado)
for _i, (_n, _a, _g, _s, _d) in enumerate(RESPALDO, 1):
    indice[f"resp-{_i}"] = {"id": f"resp-{_i}", "titulo": _n, "desc": _d, "desc_completa": True,
                            "generos": _g, "slugs": _s, "plataformas": [], "imagen": "",
                            "lanzamiento": _a, "rating": None, "metacritic": None}


# ======================= catálogo (API pública RAWG) =======================
def rawg(ruta, **params):
    params["key"] = RAWG_KEY
    req = urllib.request.Request(f"{RAWG_URL}/{ruta}?{urllib.parse.urlencode(params)}",
                                 headers={"User-Agent": "subastas-unitropico"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.load(r)


def item_rawg(g):
    imagen = g.get("background_image") or ""
    if "/media/games/" in imagen:                   # versión reducida: carga mucho más rápido
        imagen = imagen.replace("/media/games/", "/media/crop/600/400/games/")
    generos = [x["name"] for x in g.get("genres") or []]
    return {"id": f"rawg-{g['id']}", "titulo": str(g["name"]), "desc": "", "desc_completa": False,
            "generos": [GENEROS_ES.get(n, n) for n in generos], "slugs": [],
            "plataformas": [p["platform"]["name"] for p in g.get("parent_platforms") or []],
            "imagen": imagen, "lanzamiento": (g.get("released") or "")[:4],
            "rating": g.get("rating") or None, "metacritic": g.get("metacritic")}


def buscar_catalogo(q, genero, pagina):
    """Devuelve (juegos, hay_mas, degradado). Sin clave o sin conexión usa el catálogo de ejemplo;
    degradado=True indica que había clave pero RAWG no respondió."""
    if RAWG_KEY:
        clave = (q.lower(), genero, pagina)
        with lock:
            hit = cache_busquedas.get(clave)
        if hit and time.time() - hit[0] < TTL_CACHE:
            return hit[1]
        try:
            params = {"page_size": 24, "page": pagina}
            if q:
                params["search"] = q
            else:
                params["ordering"] = "-added"           # los más populares primero
            if genero:
                params["genres"] = genero
            datos = rawg("games", **params)
            items = []
            with lock:
                for g in datos.get("results", []):
                    it = item_rawg(g)
                    items.append(indice.setdefault(it["id"], it))
                res = (items, bool(datos.get("next")), False)
                cache_busquedas[clave] = (time.time(), res)
            return res
        except Exception as e:                          # clave inválida, cuota, sin internet...
            print(f"RAWG no disponible ({e}); se usa el catálogo de ejemplo")
    items = [i for i in indice.values() if i["id"].startswith("resp-")
             and (not q or q.lower() in i["titulo"].lower())
             and (not genero or genero in i["slugs"])]
    return items, False, bool(RAWG_KEY)


def obtener_juego(cid):
    """Juego del catálogo con descripción. Consulta el detalle en RAWG si falta (fuera del lock)."""
    with lock:
        it = indice.get(cid)
    if not it:
        return None
    if not it["desc_completa"] and RAWG_KEY and cid.startswith("rawg-"):
        try:
            d = rawg(f"games/{cid[5:]}")
            texto = " ".join((d.get("description_raw") or "").split())
            if len(texto) > 300:
                texto = texto[:297].rsplit(" ", 1)[0] + "..."
            if texto:
                it["desc"] = texto
            it["desc_completa"] = True
        except Exception as e:
            print(f"No se pudo leer el detalle del juego ({e})")
    if not it["desc"]:
        it["desc"] = "Videojuego de " + (", ".join(it["generos"]) or "género sin definir") + \
                     (f", lanzado en {it['lanzamiento']}." if it["lanzamiento"] else ".")
    return it


def estado_catalogo(cid):
    with lock:
        if any(v["catalogo_id"] == cid for v in inventario):
            return "vendido"
        if any(s["catalogo_id"] == cid and s["estado"] in ("espera", "activa")
               for s in salas.values()):
            return "en_subasta"
    return "disponible"


# ======================= base de datos (SQLite) =======================
def db():
    c = sqlite3.connect(DB_PATH, timeout=10)
    c.row_factory = sqlite3.Row
    return c


def ahora():
    return time.strftime("%Y-%m-%d %H:%M")


def iniciar_db():
    with closing(db()) as c, c:
        c.executescript("""
            CREATE TABLE IF NOT EXISTS cuentas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                usuario TEXT NOT NULL UNIQUE COLLATE NOCASE,
                correo TEXT NOT NULL UNIQUE COLLATE NOCASE,
                clave TEXT,
                google_sub TEXT UNIQUE,
                creada TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS ventas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item TEXT NOT NULL, descripcion TEXT, imagen TEXT, origen TEXT,
                catalogo_id TEXT, vendedor TEXT, comprador TEXT, precio REAL, fecha TEXT);""")
        if c.execute("SELECT COUNT(*) FROM ventas").fetchone()[0] == 0 and ARCHIVO_INV.exists():
            try:                                     # migra el inventario antiguo (JSON) una sola vez
                for v in json.loads(ARCHIVO_INV.read_text("utf-8")):
                    c.execute("INSERT INTO ventas (item, descripcion, imagen, origen, catalogo_id, vendedor,"
                              " comprador, precio, fecha) VALUES (?,?,?,?,?,?,?,?,?)",
                              (v["item"], v.get("desc", ""), v.get("imagen", ""), v.get("origen"),
                               v.get("catalogo_id"), v.get("vendedor"), v.get("comprador"),
                               v.get("precio"), v.get("fecha")))
                os.replace(ARCHIVO_INV, str(ARCHIVO_INV) + ".migrado")
                print("Inventario antiguo migrado a la base de datos")
            except (OSError, ValueError, KeyError) as e:
                print(f"No se pudo migrar el inventario antiguo ({e})")
    with closing(db()) as c:
        for r in c.execute("SELECT * FROM ventas ORDER BY id"):
            inventario.append({"id": r["id"], "item": r["item"], "desc": r["descripcion"] or "",
                               "imagen": r["imagen"] or "", "origen": r["origen"],
                               "catalogo_id": r["catalogo_id"], "vendedor": r["vendedor"],
                               "comprador": r["comprador"], "precio": r["precio"], "fecha": r["fecha"]})


def registrar_venta(s):
    """Suma el objeto vendido al inventario (catálogo o propio) y lo guarda en la base de datos."""
    with lock:
        fecha = ahora()
        with closing(db()) as c, c:
            cur = c.execute("INSERT INTO ventas (item, descripcion, imagen, origen, catalogo_id, vendedor,"
                            " comprador, precio, fecha) VALUES (?,?,?,?,?,?,?,?,?)",
                            (s["item"], s["desc"], s["imagen"], s["origen"], s["catalogo_id"],
                             s["vendedor"], s["lider"], s["actual"], fecha))
        inventario.append({"id": cur.lastrowid, "item": s["item"], "desc": s["desc"],
                           "imagen": s["imagen"], "origen": s["origen"],
                           "catalogo_id": s["catalogo_id"], "vendedor": s["vendedor"],
                           "comprador": s["lider"], "precio": s["actual"], "fecha": fecha})


# ======================= mensajes =======================
def enviar(u, msg):
    u["cola"].put(msg)


def error(u, texto):
    enviar(u, {"tipo": "error", "texto": texto})


def rol(s, tok):
    if tok == s["vendedor_tok"]:
        return "vendedor"
    return "participante" if tok in s["participantes"] else "espectador"


def resumen(s):
    return {"id": s["id"], "item": s["item"], "imagen": s["imagen"], "origen": s["origen"],
            "vendedor": s["vendedor"], "estado": s["estado"], "inicial": s["inicial"],
            "actual": s["actual"], "lider": s["lider"], "duracion": s["duracion"],
            "personas": len(s["miembros"])}


def info_sala(s):
    restante = s["duracion"]
    if s["estado"] == "activa":
        restante = max(0, round(s["fin"] - time.time()))
    elif s["estado"] != "espera":
        restante = 0
    d = resumen(s)
    d.update({"desc": s["desc"], "ficha": s["ficha"], "restante": restante, "pujas": s["pujas"],
              "asistentes": [[usuarios[t]["nombre"], rol(s, t)]
                             for t in s["miembros"] if t in usuarios]})
    return d


def difundir_salas():
    lista = [resumen(s) for s in salas.values()]
    for u in usuarios.values():
        enviar(u, {"tipo": "salas", "lista": lista})


def difundir_estado(s):
    info = info_sala(s)
    for t in list(s["miembros"]):
        if t in usuarios:
            enviar(usuarios[t], {"tipo": "estado", "rol": rol(s, t), "sala": info})


def chat_sala(s, de, texto):
    s["chat"] = (s["chat"] + [[de, texto]])[-80:]
    for t in list(s["miembros"]):
        if t in usuarios:
            enviar(usuarios[t], {"tipo": "chat", "sala": s["id"], "de": de, "texto": texto})


def sala_de(u):
    return salas.get(u["sala"]) if u["sala"] is not None else None


def imagen_valida(url):
    return url if url.startswith(("http://", "https://")) and len(url) <= 500 else ""


# ======================= acciones =======================
def crear_sala(u, m):
    if u["modo"] != "vendedor":
        return error(u, "Solo los vendedores pueden crear subastas.")
    try:
        precio, seg = float(m["precio"]), int(m["segundos"])
        assert precio >= 0 and 5 <= seg <= 3600
    except (KeyError, ValueError, TypeError, AssertionError):
        return error(u, "Precio o duración inválidos (duración entre 5 y 3600 s).")
    cid = m.get("catalogo_id")
    juego = obtener_juego(str(cid)) if cid else None     # puede llamar a la API: fuera del lock
    ficha = None
    with lock:
        if cid:                                          # juego del catálogo (RAWG)
            it = juego
            if not it:
                return error(u, "Ese juego ya no está disponible. Búscalo de nuevo en el catálogo.")
            est = estado_catalogo(cid)
            if est != "disponible":
                return error(u, "Ese juego ya se vendió." if est == "vendido"
                             else "Ese juego ya está en subasta.")
            item, desc, imagen, origen = it["titulo"], it["desc"], it["imagen"], "catalogo"
            ficha = {k: it[k] for k in ("generos", "plataformas", "lanzamiento", "rating", "metacritic")}
        else:                                            # subasta propia, fuera del catálogo
            item = str(m.get("item", "")).strip()[:60]
            if not item:
                return error(u, "Escribe el nombre del objeto.")
            desc = str(m.get("desc", "")).strip()[:300]
            imagen = imagen_valida(str(m.get("imagen", "")).strip())
            origen, cid = "personalizado", None
        salir_de_sala(u)
        sid = next(contador)
        s = {"id": sid, "item": item, "desc": desc, "imagen": imagen, "origen": origen,
             "catalogo_id": cid, "ficha": ficha, "inicial": precio, "actual": precio, "lider": None,
             "vendedor": u["nombre"], "vendedor_tok": u["token"], "duracion": seg,
             "fin": None, "estado": "espera", "pujas": [], "chat": [],
             "miembros": {u["token"]}, "participantes": set(), "cierra": None}
        salas[sid] = s
        u["sala"] = sid
        enviar(u, {"tipo": "entrar", "sala": sid, "chat": []})
        chat_sala(s, "*", "Sala creada. Cuando haya participantes, inicia la subasta.")
        difundir_estado(s)
        difundir_salas()
        print(f"[sala {sid}] «{item}» ({origen}) creada por {u['nombre']}")


def unirse(u, sid):
    with lock:
        s = salas.get(sid)
        if not s:
            return error(u, "Esa sala ya no existe.")
        if u["sala"] == sid:
            return
        salir_de_sala(u)
        u["sala"] = sid
        s["miembros"].add(u["token"])
        if s["estado"] == "espera" and u["token"] != s["vendedor_tok"] and u["modo"] == "comprador":
            s["participantes"].add(u["token"])           # antes del inicio: participante
        enviar(u, {"tipo": "entrar", "sala": sid, "chat": s["chat"][-50:]})
        chat_sala(s, "*", f"{u['nombre']} entró como {rol(s, u['token'])}")
        difundir_estado(s)
        difundir_salas()


def cerrar_sala(s, motivo):
    with lock:
        for t in list(s["miembros"]):
            if t in usuarios:
                usuarios[t]["sala"] = None
                enviar(usuarios[t], {"tipo": "sala_cerrada", "texto": motivo})
        s["miembros"].clear()
        salas.pop(s["id"], None)
        difundir_salas()
        print(f"[sala {s['id']}] cerrada: {motivo}")


def salir_de_sala(u, desconexion=False):
    with lock:
        s = salas.get(u["sala"]) if u["sala"] is not None else None
        u["sala"] = None
        if not s:
            return
        tok = u["token"]
        s["miembros"].discard(tok)
        es_vendedor = tok == s["vendedor_tok"]
        if s["estado"] == "espera":
            s["participantes"].discard(tok)
            if es_vendedor:
                return cerrar_sala(s, f"{u['nombre']} cerró la sala «{s['item']}».")
        elif es_vendedor and desconexion and s["estado"] == "activa":
            detener_sala(s, "El vendedor se desconectó: subasta detenida, sin ganador.")
        chat_sala(s, "*", f"{u['nombre']} salió")
        difundir_estado(s)
        difundir_salas()


def iniciar(u):
    with lock:
        s = sala_de(u)
        if not s or u["token"] != s["vendedor_tok"]:
            return error(u, "Solo el vendedor puede iniciar la subasta.")
        if s["estado"] != "espera":
            return error(u, "La subasta ya fue iniciada.")
        s["estado"], s["fin"] = "activa", time.time() + s["duracion"]
        chat_sala(s, "*", f"¡Comienza la subasta de «{s['item']}»!")
        difundir_estado(s)
        difundir_salas()
        print(f"[sala {s['id']}] iniciada")


def detener_sala(s, motivo):
    s["estado"], s["cierra"] = "cancelada", time.time() + RETENCION
    chat_sala(s, "*", motivo)
    print(f"[sala {s['id']}] detenida")


def detener(u):
    with lock:
        s = sala_de(u)
        if not s or u["token"] != s["vendedor_tok"]:
            return error(u, "Solo el vendedor puede detener la subasta.")
        if s["estado"] != "activa":
            return error(u, "La subasta no está en curso.")
        detener_sala(s, "El vendedor detuvo la subasta. No hay ganador.")
        difundir_estado(s)
        difundir_salas()


def cancelar_sala(u):
    with lock:
        s = sala_de(u)
        if not s or u["token"] != s["vendedor_tok"]:
            return error(u, "Solo el vendedor puede cancelar la sala.")
        cerrar_sala(s, f"El vendedor canceló la sala «{s['item']}».")


def pujar(u, m):
    try:
        monto = float(m["monto"])
    except (KeyError, ValueError, TypeError):
        return error(u, "Monto inválido.")
    with lock:
        s = sala_de(u)
        if not s:
            return error(u, "No estás en una sala.")
        if u["modo"] != "comprador":
            return error(u, "Solo los compradores pueden pujar.")
        r = rol(s, u["token"])
        if r == "vendedor":
            return error(u, "No puedes pujar en tu propia subasta.")
        if r == "espectador":
            return error(u, "Eres espectador: solo pujan quienes entraron antes del inicio.")
        if s["estado"] != "activa" or s["fin"] - time.time() <= 0:
            return error(u, "La subasta no está en curso.")
        if s["lider"] is None and monto < s["inicial"]:
            return error(u, f"La puja mínima es ${s['inicial']:,.2f}")
        if s["lider"] is not None and monto <= s["actual"]:
            return error(u, f"Tu puja debe superar ${s['actual']:,.2f}")
        s["actual"], s["lider"] = monto, u["nombre"]
        s["pujas"] = (s["pujas"] + [[u["nombre"], monto, time.strftime("%H:%M:%S")]])[-30:]
        chat_sala(s, "*", f"{u['nombre']} pujó ${monto:,.2f}")
        difundir_estado(s)
        difundir_salas()


def chatear(u, texto):
    if u["modo"] == "visitante":
        return error(u, "Los visitantes solo pueden mirar. Crea una cuenta para chatear.")
    texto = str(texto).strip()[:300]
    with lock:
        s = sala_de(u)
        if s and texto:
            chat_sala(s, u["nombre"], texto)


def acciones(u, m):
    t = m.get("tipo")
    if t == "crear_sala":
        crear_sala(u, m)
    elif t == "unirse":
        try:
            unirse(u, int(m.get("sala")))
        except (TypeError, ValueError):
            pass
    elif t == "salir":
        salir_de_sala(u)
    elif t == "iniciar":
        iniciar(u)
    elif t == "detener":
        detener(u)
    elif t == "cancelar_sala":
        cancelar_sala(u)
    elif t == "puja":
        pujar(u, m)
    elif t == "chat":
        chatear(u, m.get("texto", ""))


# ======================= reloj =======================
def finalizar(s):
    s["estado"], s["cierra"] = "finalizada", time.time() + RETENCION
    if s["lider"]:
        registrar_venta(s)
        chat_sala(s, "*", f"¡Vendido! Gana {s['lider']} con ${s['actual']:,.2f}. "
                          "El objeto pasa al inventario vendido.")
    else:
        chat_sala(s, "*", "Subasta terminada sin pujas.")
    difundir_estado(s)
    print(f"[sala {s['id']}] finalizada (ganador: {s['lider']})")


def reloj():
    while True:
        time.sleep(1)
        with lock:
            cambio = False
            for s in list(salas.values()):
                if s["estado"] == "activa":
                    rest = s["fin"] - time.time()
                    if rest <= 0:
                        finalizar(s)
                        cambio = True
                    else:
                        for t in list(s["miembros"]):
                            if t in usuarios:
                                enviar(usuarios[t], {"tipo": "tick", "sala": s["id"],
                                                     "restante": round(rest)})
                elif s["estado"] in ("finalizada", "cancelada") and not s["miembros"] \
                        and time.time() > s["cierra"]:
                    del salas[s["id"]]
                    cambio = True
            for tok, u in list(usuarios.items()):        # usuarios que no volvieron
                if not u["conectado"] and time.time() - u["visto"] > GRACIA:
                    quitar_usuario(tok)
                    cambio = True
            if cambio:
                difundir_salas()


def nombres():
    return ", ".join(u["nombre"] for u in usuarios.values()) or "nadie"


# ======================= HTTP =======================
TIPOS = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8"}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def responder(self, obj, codigo=200):
        cuerpo = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        if url.path == "/api/catalogo":
            qs = urllib.parse.parse_qs(url.query)
            q = qs.get("q", [""])[0].strip()[:60]
            genero = qs.get("genero", [""])[0].strip()[:40]
            try:
                pagina = max(1, min(int(qs.get("pagina", ["1"])[0]), 50))
            except ValueError:
                pagina = 1
            items, hay_mas, degradado = buscar_catalogo(q, genero, pagina)   # sin lock: puede tardar
            limpios = [{k: v for k, v in i.items() if k not in ("desc_completa", "slugs")}
                       for i in items]
            self.responder({"items": limpios, "hay_mas": hay_mas, "sin_clave": not RAWG_KEY,
                            "degradado": degradado})
        elif url.path == "/api/estados":                  # juegos que ya no se pueden subastar
            with lock:
                est = {v["catalogo_id"]: "vendido" for v in inventario if v["catalogo_id"]}
                for s in salas.values():
                    if s["catalogo_id"] and s["estado"] in ("espera", "activa"):
                        est.setdefault(s["catalogo_id"], "en_subasta")
                self.responder(est)
        elif url.path == "/api/config":                   # datos públicos para la página
            self.responder({"google_client_id": GOOGLE_ID})
        elif url.path == "/api/inventario":
            u = usuarios.get(self.headers.get("X-Token", ""))
            mios = urllib.parse.parse_qs(url.query).get("mios", [""])[0] == "1"
            campo = {"comprador": "comprador", "vendedor": "vendedor"}.get(u["modo"]) if u else None
            with lock:
                lista = [v for v in inventario[::-1]
                         if not mios or (campo and v[campo] == u["nombre"])]
                self.responder({"items": lista, "total": sum(v["precio"] for v in lista)})
        elif url.path == "/api/eventos":
            self.eventos(urllib.parse.parse_qs(url.query).get("token", [""])[0])
        else:
            self.estatico(url.path)

    def do_POST(self):
        try:
            largo = int(self.headers.get("Content-Length") or 0)
            m = json.loads(self.rfile.read(min(largo, 65536)) or b"{}")
            assert isinstance(m, dict)
        except (ValueError, AssertionError):
            return self.responder({"ok": False, "texto": "Petición inválida"}, 400)
        if self.path == "/api/login":
            self.responder(*login(m))
        elif self.path == "/api/registro":
            self.responder(*registro(m))
        elif self.path == "/api/login-google":
            self.responder(*login_google(m))
        elif self.path == "/api/visitante":
            self.responder(*visitante())
        elif self.path == "/api/logout":
            self.responder(*logout(self.headers.get("X-Token", "")))
        elif self.path == "/api/accion":
            u = usuarios.get(self.headers.get("X-Token", ""))
            if not u:
                return self.responder({"ok": False, "texto": "Sesión inválida"}, 401)
            acciones(u, m)
            self.responder({"ok": True})
        else:
            self.responder({"ok": False}, 404)

    def estatico(self, ruta):
        nombre = "index.html" if ruta == "/" else ruta[len("/static/"):] if ruta.startswith("/static/") else None
        f = (STATIC / nombre).resolve() if nombre else None
        if not f or STATIC.resolve() not in f.parents or not f.is_file():
            return self.responder({"ok": False, "texto": "No encontrado"}, 404)
        cuerpo = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", TIPOS.get(f.suffix, "application/octet-stream"))
        self.send_header("Content-Length", str(len(cuerpo)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(cuerpo)

    def sse(self, msg):
        self.wfile.write(b"data: " + json.dumps(msg, ensure_ascii=False).encode() + b"\n\n")
        self.wfile.flush()

    def eventos(self, token):
        u = usuarios.get(token)
        if not u:
            return self.responder({"ok": False}, 401)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        with lock:                                   # una conexión nueva reemplaza a la anterior
            u["gen"] += 1
            gen, u["conectado"] = u["gen"], True
            while not u["cola"].empty():
                u["cola"].get_nowait()
            inicial = [{"tipo": "hola", "nombre": u["nombre"]},
                       {"tipo": "salas", "lista": [resumen(s) for s in salas.values()]}]
            s = sala_de(u)
            if s:                                    # si recargó la página, vuelve a su sala
                inicial += [{"tipo": "entrar", "sala": s["id"], "chat": s["chat"][-50:]},
                            {"tipo": "estado", "rol": rol(s, u["token"]), "sala": info_sala(s)}]
            u["cola"].put({"tipo": "ping"})          # despierta la conexión anterior
        try:
            for m in inicial:
                self.sse(m)
            while u["gen"] == gen:
                try:
                    m = u["cola"].get(timeout=15)
                except queue.Empty:
                    m = {"tipo": "ping"}
                if u["gen"] != gen:
                    if m["tipo"] != "ping":
                        u["cola"].put(m)
                    break
                self.sse(m)
        except OSError:
            pass
        finally:
            with lock:
                if u["gen"] == gen:
                    u["conectado"], u["visto"] = False, time.time()


# ======================= cuentas y sesiones =======================
def leer_google_id():
    """ID de cliente de Google (es público). Variable GOOGLE_CLIENT_ID o archivo google_client_id.txt."""
    v = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    if not v:
        try:
            v = (BASE / "google_client_id.txt").read_text("utf-8").strip()
        except OSError:
            v = ""
    return v


GOOGLE_ID = leer_google_id()
USUARIO_RE = re.compile(r"^[A-Za-z0-9_.-]{3,20}$")
CORREO_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
ITERACIONES = 200_000
intentos = {}                     # identificador -> horas de intentos fallidos


def hashear(clave):
    sal = secrets.token_bytes(16)
    h = hashlib.pbkdf2_hmac("sha256", clave.encode(), sal, ITERACIONES)
    return f"pbkdf2${ITERACIONES}${sal.hex()}${h.hex()}"


def verificar(clave, guardado):
    try:
        _, it, sal, h = guardado.split("$")
        calc = hashlib.pbkdf2_hmac("sha256", clave.encode(), bytes.fromhex(sal), int(it))
        return hmac.compare_digest(calc.hex(), h)
    except (ValueError, AttributeError):
        return False                                   # cuenta sin contraseña (Google) o dato dañado


def bloqueado(k):
    t = time.time()
    intentos[k] = [x for x in intentos.get(k, []) if t - x < 300]
    return len(intentos[k]) >= 5


def crear_cuenta(usuario, correo, clave):
    usuario, correo = usuario.strip(), correo.strip().lower()
    if not USUARIO_RE.match(usuario):
        return None, "El usuario debe tener de 3 a 20 caracteres: letras, números, punto, guion o guion bajo."
    if usuario.lower().startswith("visitante"):
        return None, "Ese nombre de usuario no está disponible."
    if not CORREO_RE.match(correo) or len(correo) > 120:
        return None, "Escribe un correo válido."
    if not 6 <= len(clave) <= 100:
        return None, "La contraseña debe tener al menos 6 caracteres."
    try:
        with closing(db()) as c, c:
            cur = c.execute("INSERT INTO cuentas (usuario, correo, clave, creada) VALUES (?,?,?,?)",
                            (usuario, correo, hashear(clave), ahora()))
            return {"id": cur.lastrowid, "usuario": usuario}, None
    except sqlite3.IntegrityError:
        with closing(db()) as c:
            if c.execute("SELECT 1 FROM cuentas WHERE usuario = ?", (usuario,)).fetchone():
                return None, "Ese nombre de usuario ya existe."
        return None, "Ese correo ya tiene una cuenta."


def consultar_tokeninfo(credencial):
    url = "https://oauth2.googleapis.com/tokeninfo?" + urllib.parse.urlencode({"id_token": credencial})
    with urllib.request.urlopen(url, timeout=8) as r:
        return json.load(r)


def verificar_google(credencial):
    """Valida el token de Google: que sea para ESTA aplicación, vigente y con correo verificado."""
    d = consultar_tokeninfo(credencial)
    if d.get("aud") != GOOGLE_ID:
        raise ValueError("el token es de otra aplicación")
    if d.get("iss") not in ("accounts.google.com", "https://accounts.google.com"):
        raise ValueError("emisor inválido")
    if int(d.get("exp", 0)) < time.time():
        raise ValueError("token vencido")
    if str(d.get("email_verified")).lower() != "true":
        raise ValueError("correo sin verificar")
    return d


def cuenta_google(d):
    """Busca la cuenta de esa persona de Google; si no existe, la crea (sin contraseña)."""
    sub, correo = d["sub"], d["email"].lower()
    with closing(db()) as c, c:
        f = c.execute("SELECT id, usuario FROM cuentas WHERE google_sub = ?", (sub,)).fetchone()
        if not f:                                         # ¿ya tenía cuenta con ese correo? se enlaza
            f = c.execute("SELECT id, usuario FROM cuentas WHERE correo = ?", (correo,)).fetchone()
            if f:
                c.execute("UPDATE cuentas SET google_sub = ? WHERE id = ?", (sub, f["id"]))
        if f:
            return {"id": f["id"], "usuario": f["usuario"]}
        crudo = unicodedata.normalize("NFKD", str(d.get("name") or correo.split("@")[0]))
        base = re.sub(r"[^A-Za-z0-9_.-]", "", crudo.encode("ascii", "ignore").decode())[:16]
        if len(base) < 3 or base.lower().startswith("visitante"):
            base = "usuario"
        nombre, n = base, 1
        while c.execute("SELECT 1 FROM cuentas WHERE usuario = ?", (nombre,)).fetchone():
            n += 1
            nombre = f"{base}{n}"[:20]
        cur = c.execute("INSERT INTO cuentas (usuario, correo, clave, google_sub, creada) VALUES (?,?,NULL,?,?)",
                        (nombre, correo, sub, ahora()))
        return {"id": cur.lastrowid, "usuario": nombre}


def respuesta_sesion(tok, u):
    return {"ok": True, "token": tok, "nombre": u["nombre"], "modo": u["modo"]}


def abrir_sesion(nombre, modo, cuenta=None):
    with lock:
        if cuenta is not None:                            # misma cuenta en otro lugar: reemplaza la sesión
            for tok, viejo in list(usuarios.items()):
                if viejo["cuenta"] == cuenta:
                    quitar_usuario(tok)
        tok = secrets.token_urlsafe(16)
        usuarios[tok] = {"token": tok, "nombre": nombre, "modo": modo, "cuenta": cuenta, "sala": None,
                         "cola": queue.Queue(), "conectado": False, "visto": time.time(), "gen": 0}
        print(f"[+] {nombre} entró como {modo} | conectados: {nombres()}")
        return respuesta_sesion(tok, usuarios[tok]), 200


def quitar_usuario(tok):
    with lock:
        u = usuarios.pop(tok, None)
        if not u:
            return
        salir_de_sala(u, desconexion=True)
        u["gen"] += 1                                     # termina su conexión de eventos
        u["cola"].put({"tipo": "ping"})
        print(f"[-] {u['nombre']} salió | conectados: {nombres()}")
        difundir_salas()


def login(m):
    tok = str(m.get("token", ""))
    with lock:
        if tok in usuarios:                               # retomar sesión (recarga de página)
            return respuesta_sesion(tok, usuarios[tok]), 200
    if m.get("modo") not in ("comprador", "vendedor"):
        return {"ok": False, "texto": "Elige cómo quieres entrar."}, 200
    ident, clave = str(m.get("usuario", "")).strip()[:120], str(m.get("clave", ""))[:100]
    if not ident or not clave:
        return {"ok": False, "texto": "Escribe tu usuario y tu contraseña."}, 200
    k = ident.lower()
    if bloqueado(k):
        return {"ok": False, "texto": "Demasiados intentos fallidos. Espera unos minutos."}, 200
    with closing(db()) as c:
        f = c.execute("SELECT id, usuario, clave FROM cuentas WHERE usuario = ? OR correo = ?",
                      (ident, k)).fetchone()
    if not f or not verificar(clave, f["clave"]):
        intentos.setdefault(k, []).append(time.time())
        if f and f["clave"] is None:
            return {"ok": False, "texto": "Esta cuenta se creó con Google. Usa el botón de Google."}, 200
        return {"ok": False, "texto": "Usuario o contraseña incorrectos."}, 200
    intentos.pop(k, None)
    return abrir_sesion(f["usuario"], m["modo"], f["id"])


def registro(m):
    if m.get("modo") not in ("comprador", "vendedor"):
        return {"ok": False, "texto": "Elige cómo quieres entrar."}, 200
    cuenta, err = crear_cuenta(str(m.get("usuario", "")), str(m.get("correo", "")), str(m.get("clave", "")))
    if err:
        return {"ok": False, "texto": err}, 200
    return abrir_sesion(cuenta["usuario"], m["modo"], cuenta["id"])


def login_google(m):
    if m.get("modo") not in ("comprador", "vendedor"):
        return {"ok": False, "texto": "Elige cómo quieres entrar."}, 200
    if not GOOGLE_ID:
        return {"ok": False, "texto": "El acceso con Google no está configurado."}, 200
    try:
        cuenta = cuenta_google(verificar_google(str(m.get("credential", ""))))
    except Exception as e:
        print(f"Google: no se pudo validar el acceso ({e})")
        return {"ok": False, "texto": "No se pudo validar tu cuenta de Google."}, 200
    return abrir_sesion(cuenta["usuario"], m["modo"], cuenta["id"])


def visitante():
    with lock:
        while True:
            nombre = f"Visitante-{random.randint(1000, 9999)}"
            if not any(u["nombre"] == nombre for u in usuarios.values()):
                break
    return abrir_sesion(nombre, "visitante")


def logout(tok):
    quitar_usuario(tok)
    return {"ok": True}, 200


if __name__ == "__main__":
    iniciar_db()
    print("Google: " + ("activado" if GOOGLE_ID else "sin configurar (ver google_client_id.txt)"))
    if RAWG_KEY:
        print("Catálogo: RAWG activado")
    else:
        print("Catálogo: SIN clave de RAWG, se usa un catálogo de ejemplo.\n"
              "  Para activar RAWG crea el archivo rawg_key.txt con tu clave (rawg.io/apidocs)\n"
              "  o define la variable de entorno RAWG_API_KEY.")
    threading.Thread(target=reloj, daemon=True).start()
    srv = ThreadingHTTPServer((HOST, PORT), H)
    srv.daemon_threads = True
    print(f"Subastas en http://localhost:{PORT}  (Ctrl+C para detener)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor detenido")
